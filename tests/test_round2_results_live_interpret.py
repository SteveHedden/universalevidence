import copy
import importlib

import pytest

importlib.import_module("scripts.query_v2")
rules = importlib.import_module("live_result_rules")
identity = importlib.import_module("live_result_identity")
contracts = importlib.import_module("live_result_contracts")

P = rules.PREFIX
NCT = "NCT99999991"
SOURCE = "https://clinicaltrials.gov/study/" + NCT
IV = "https://example.invalid/iv/Training"
MAPPING = {"training": [(IV, "Training")]}
HAZ = P + "vocab/indicators/HeightForAgeZScore"


@pytest.fixture(autouse=True)
def no_reviewed_files(monkeypatch):
    monkeypatch.setattr(rules, "reviewed_interventions", dict)
    monkeypatch.setattr(rules, "contextual_measure", lambda *args: None)
    monkeypatch.setattr(rules, "has_scoped_identity", lambda *args: False)
    monkeypatch.setattr(rules, "scoped_measure", lambda *args: None)
    monkeypatch.setattr(contracts, "context_contract", lambda study, outcome: {})
    monkeypatch.setattr(identity, "preferred_labels", lambda concepts: {c: "Label of " + c for c in concepts})


def make_study(**outcome_over):
    outcome = {
        "title": "Height-for-age z-score", "unitOfMeasure": "z-score", "paramType": "MEAN",
        "reportingStatus": "POSTED", "timeFrame": "6 months", "populationDescription": "All children",
        "groups": [{"id": "G1", "title": "Training"}, {"id": "G2", "title": "Control"}],
        "classes": [{"categories": [{"measurements": [{"groupId": "G1", "value": "0.3"},
                                                     {"groupId": "G2", "value": "0.1"}]}]}],
        "analyses": [{"groupIds": ["G1", "G2"], "groupDescription": "Training minus Control",
                      "paramType": "Mean Difference", "paramValue": "0.2"}]}
    outcome.update(outcome_over)
    return {"hasResults": True, "protocolSection": {
        "identificationModule": {"nctId": NCT, "briefTitle": "A made-up trial"},
        "armsInterventionsModule": {
            "armGroups": [{"label": "Training", "type": "EXPERIMENTAL"}, {"label": "Control", "type": "NO_INTERVENTION"}],
            "interventions": [{"name": "training", "type": "BEHAVIORAL", "armGroupLabels": ["Training"]}]}},
        "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [outcome]}}}


def run(study):
    return rules.interpret(study, MAPPING)


def first_outcome(study):
    return study["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"][0]


def test_supported_outcome_yields_arm_rows_and_one_comparison():
    result = run(make_study())
    assert [r["value"] for r in result["rows"]] == ["0.3", "0.1", "0.2"]
    assert [r["comparison"]["kind"] for r in result["rows"]] == [
        "arm_level", "arm_level", "source_comparison"]
    assert (result["status"], result["version"], len(result["sha256"]), result["publication_fallback_eligible"]) == (
        "available", "live-results-v3", 64, False)


def test_arm_row_carries_full_source_context():
    row = run(make_study())["rows"][0]
    path = "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0/classes/0/categories/0/measurements/0"
    assert {k: row[k] for k in ("study", "indicator", "indicator_label", "states", "unit", "direction", "timing",
                                "subgroup", "interpretation", "value")} == {
        "study": P + "studies/ctgov/" + NCT, "indicator": HAZ, "indicator_label": "Height-for-age z-score",
        "states": [P + "vocab/states/Stunting", P + "vocab/states/ChildGrowth"], "unit": "z-score",
        "direction": "unknown/unsupported", "timing": "6 months", "subgroup": "All children",
        "interpretation": "Source-reported result; no pooled effect or inferred component effect", "value": "0.3"}
    assert row["measurement"].startswith(SOURCE + "/response/") and row["measurement"].endswith(path)
    assert (row["result_interventions"], row["preferred_labels"]) == ([IV], {IV: "Label of " + IV})
    assert row["citations"] == [{"url": SOURCE, "citation": "A made-up trial"}]
    assert row["comparison"]["reason"] == "Descriptive measurement; not an intervention effect"


def test_arm_row_context_and_uncertainty():
    row = run(make_study(dispersionType="STANDARD_DEVIATION"))["rows"][1]
    context = row["comparison"]["context"]
    assert (context["components"], context["mapping_status"], context["statistic"], context["group"]) == (
        [], "mapped", "MEAN", {"id": "G2", "title": "Control"})
    assert row["uncertainty"] == {"dispersionType": "STANDARD_DEVIATION"}


def test_comparison_row_orientation_summary_and_direction():
    row = run(make_study())["rows"][2]
    assert row["direction"] == "increase"
    assert row["summary_mapping"]["tested"] == [IV]
    assert {k: v for k, v in row["summary_mapping"].items() if k not in ("contrast_id", "measurement")} == {
        "estimand": "pairwise", "tested": [IV], "comparator": [], "background": [], "package": False,
        "group_labels": ["Training", "Control"], "selected": True, "study": P + "studies/ctgov/" + NCT,
        "indicator": HAZ, "unit": "z-score", "model_context": "Mean Difference of height-for-age z-score",
        "effect_multiplier": 1}
    assert (row["unit"], row["comparison"]["orientation"], row["comparison"]["estimand"]) == (
        "z-score", "forward", "pairwise")


def test_reverse_orientation_negates_the_effect_multiplier():
    study = make_study()
    first_outcome(study)["analyses"][0]["groupDescription"] = "Control minus Training"
    row = run(study)["rows"][2]
    assert row["summary_mapping"]["effect_multiplier"] == -1
    assert row["comparison"]["ordered_groups"] == ["Control", "Training"]
    assert row["comparison"]["attribution"] == {"tested": [], "comparator": [IV], "background": [], "package": False}


def test_unordered_comparison_gets_no_summary_and_a_coverage_note():
    study = make_study()
    analysis = first_outcome(study)["analyses"][0]
    analysis["groupDescription"] = "Training versus Control"
    result = run(study)
    row = result["rows"][2]
    assert (row["direction"], "summary_mapping" in row, row["comparison"]["semantics"]) == (
        "unknown/unsupported", False, "unsupported")
    assert result["coverage"] == [{
        "locator": "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0/analyses/0",
        "status": "unsupported_summary", "title": "Height-for-age z-score", "source_analysis": analysis,
        "reason": "Explicit orientation and unambiguous arm/component mapping required"}]


def test_invalid_source_is_reported_not_raised():
    study = make_study()
    study["protocolSection"]["armsInterventionsModule"]["interventions"][0]["name"] = 4
    assert run(study) == {"rows": [], "status": "invalid_source", "version": "live-results-v3",
                          "reason": "interventions/0/name: expected text"}
    assert run({"protocolSection": {"identificationModule": {"nctId": NCT}, "armsInterventionsModule": []}})[
        "status"] == "invalid_source"


@pytest.mark.parametrize("study_edit,reason", [
    ({"hasResults": False}, "Outcome results are not posted"),
    ({"reportingStatus": "PENDING"}, "Outcome results are not posted"),
    ({"title": "Unknown score"}, "Unsupported or ambiguous measure/unit semantics"),
    ({"unitOfMeasure": "cm"}, "Unsupported or ambiguous measure/unit semantics"),
])
def test_unsupported_outcomes_list_every_measurement_in_coverage(study_edit, reason):
    study = make_study()
    if "hasResults" in study_edit:
        study["hasResults"] = False
    else:
        first_outcome(study).update(study_edit)
    result = run(study)
    base = "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0"
    assert result["rows"] == []
    assert result["coverage"] == [
        {"locator": base, "title": first_outcome(study)["title"], "status": "unsupported", "reason": reason},
        {"locator": base + "/classes/0/categories/0/measurements/0", "status": "unsupported", "reason": reason},
        {"locator": base + "/classes/0/categories/0/measurements/1", "status": "unsupported", "reason": reason}]
    assert result["status"] == "unsupported"


def test_outcome_never_collected_is_noted_without_rows():
    result = run(make_study(populationDescription="Data were Never Collected"))
    assert result["rows"] == []
    assert result["coverage"] == [{
        "locator": "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0", "title": "Height-for-age z-score",
        "status": "not_collected", "reason": "Data were Never Collected"}]


def test_duplicate_group_ids_stop_the_outcome():
    result = run(make_study(groups=[{"id": "G1", "title": "A"}, {"id": "G1", "title": "B"}]))
    assert (result["rows"], result["coverage"]) == ([], [{
        "locator": "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0", "status": "unsupported",
        "reason": "Duplicate group identifiers"}])


def test_unknown_group_and_unsupported_statistic_are_skipped():
    study = make_study()
    first_outcome(study)["classes"][0]["categories"][0]["measurements"][1]["groupId"] = "G9"
    result = run(study)
    base = "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0/classes/0/categories/0/measurements/1"
    assert [c for c in result["coverage"] if c["locator"] == base] == [
        {"locator": base, "status": "unsupported", "reason": "Unknown measurement group"}]
    unsupported = run(make_study(paramType="GEOMETRIC_MEAN"))
    assert [c["reason"] for c in unsupported["coverage"][:2]] == ["Unsupported arm statistic"] * 2
    assert [r["comparison"]["kind"] for r in unsupported["rows"]] == ["source_comparison"]


def test_count_statistics_use_participants_as_unit():
    study = make_study(paramType="COUNT_OF_PARTICIPANTS", analyses=[])
    for m, value in zip(first_outcome(study)["classes"][0]["categories"][0]["measurements"], ("30", "10")):
        m["value"] = value
    assert [(r["value"], r["unit"]) for r in run(study)["rows"]] == [("30", "participants"), ("10", "participants")]


def test_invalid_numbers_are_reported_and_left_without_a_value():
    study = make_study()
    first_outcome(study)["classes"][0]["categories"][0]["measurements"][0]["value"] = "not a number"
    result = run(study)
    assert [r["value"] for r in result["rows"]] == [None, "0.1", "0.2"]
    assert result["rows"][0]["direction"] == "unknown/unsupported"
    assert [(c["status"], c["locator"].rsplit("/", 1)[-1]) for c in result["coverage"]] == [
        ("invalid_numerical_value", "0")]
    assert result["status"] == "available"


def test_status_when_nothing_numeric_survives():
    study = make_study(analyses=[])
    for m in first_outcome(study)["classes"][0]["categories"][0]["measurements"]:
        m["value"] = "?"
    assert run(study)["status"] == "unsupported"
    empty = make_study()
    del empty["resultsSection"]
    empty["hasResults"] = False
    result = run(empty)
    assert (result["status"], result["rows"], result["coverage"], result["publication_fallback_eligible"]) == (
        "no_api_numerical_results", [], [], True)


def test_actual_receipt_placebo_class_drops_assigned_components():
    study = make_study()
    first_outcome(study)["classes"][0]["title"] = "Children who received Placebo"
    row = run(study)["rows"][0]
    assert (row["result_interventions"], row["comparison"]["context"]["actual_receipt"]) == ([], "placebo")


def test_repeated_identical_findings_merge_their_source_details():
    study = make_study()
    outcome = first_outcome(study)
    outcome["analyses"].append(copy.deepcopy(outcome["analyses"][0]))
    rows = run(study)["rows"]
    assert len(rows) == 3
    assert [d["locator"].rsplit("/", 1)[-1] for d in rows[2]["source_details"]] == ["0", "1"]
    outcome["analyses"][1]["paramValue"] = "0.25"
    assert len(run(study)["rows"]) == 4


def test_never_collected_needs_the_whole_phrase():
    result = run(make_study(populationDescription="Data never collect"))
    assert [c["status"] for c in result["coverage"]] == []
    assert len(result["rows"]) == 3


def test_group_without_a_matching_arm_is_unmapped():
    study = make_study()
    first_outcome(study)["groups"][0]["title"] = "No such arm"
    row = run(study)["rows"][0]
    assert (row["comparison"]["context"]["mapping_status"], row["result_interventions"]) == ("unresolved", [])
    assert run(study)["rows"][2]["comparison"]["context"]["mapping_status"] == "unresolved"


def test_comparison_uncertainty_keeps_only_reported_interval_and_p_value():
    study = make_study()
    first_outcome(study)["analyses"][0].update(
        pValue="0.03", ciPctValue="95", ciNumSides="TWO_SIDED", ciLowerLimit="0.1", ciUpperLimit="0.3", extra="drop")
    assert run(study)["rows"][2]["uncertainty"] == {
        "ciPctValue": "95", "ciNumSides": "TWO_SIDED", "ciLowerLimit": "0.1", "ciUpperLimit": "0.3",
        "pValue": "0.03", "dispersionType": None}


def test_source_details_keep_the_outcome_without_its_classes_and_analyses():
    kept = run(make_study())["rows"][0]["source_details"][0]["outcome"]
    assert sorted(kept) == ["groups", "paramType", "populationDescription", "reportingStatus", "timeFrame",
                            "title", "unitOfMeasure"]
    assert kept["title"] == "Height-for-age z-score"
