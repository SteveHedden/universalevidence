import importlib

import pytest

importlib.import_module("scripts.query_v2")
rules = importlib.import_module("live_result_rules")
identity = importlib.import_module("live_result_identity")
contracts = importlib.import_module("live_result_contracts")

NCT = "NCT99999991"
IV = "https://example.invalid/iv/Training"
IV2 = "https://example.invalid/iv/Other"
BASE = "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0"
HAZ_RULE = {"indicator": "https://example.invalid/ind/Scoped", "label": "Scoped indicator", "states": ["s"],
            "unit": "points", "quantity": "scoped quantity", "change": False, "contextual": True,
            "definition": "Defined", "scope_notes": ["note"]}


@pytest.fixture(autouse=True)
def no_reviewed_files(monkeypatch):
    monkeypatch.setattr(rules, "reviewed_interventions", dict)
    monkeypatch.setattr(rules, "contextual_measure", lambda *args: None)
    monkeypatch.setattr(rules, "has_scoped_identity", lambda *args: False)
    monkeypatch.setattr(rules, "scoped_measure", lambda *args: None)
    monkeypatch.setattr(contracts, "context_contract", lambda study, outcome: {})
    monkeypatch.setattr(identity, "preferred_labels", lambda concepts: {})


def make_study(**outcome_over):
    outcome = {
        "title": "HbA1c", "unitOfMeasure": "%", "paramType": "MEAN", "reportingStatus": "POSTED",
        "groups": [{"id": "G1", "title": "Training"}, {"id": "G2", "title": "Control"}],
        "classes": [{"categories": [{"measurements": [{"groupId": "G1", "value": "7.1"},
                                                     {"groupId": "G2", "value": "7.5"}]}]}],
        "analyses": [{"groupIds": ["G1", "G2"], "groupDescription": "Training minus Control",
                      "paramType": "Mean Difference", "paramValue": "-0.4"}]}
    outcome.update(outcome_over)
    return {"hasResults": True, "protocolSection": {
        "identificationModule": {"nctId": NCT, "briefTitle": "A made-up trial"},
        "armsInterventionsModule": {
            "armGroups": [{"label": "Training", "type": "EXPERIMENTAL"}, {"label": "Control", "type": "NO_INTERVENTION"}],
            "interventions": [{"name": "training", "type": "BEHAVIORAL", "armGroupLabels": ["Training"]}]}},
        "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [outcome]}}}


def outcome_of(study):
    return study["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"][0]


def comparison_row(study, mapping=None):
    return rules.interpret(study, {"training": [(IV, "T")]} if mapping is None else mapping)["rows"][-1]


# --- intervention map normalisation ---------------------------------------------------

@pytest.mark.parametrize("mapping,tested", [
    ({"training": [(IV, "T")]}, [IV]),
    ({"  TRAINING ": [(IV, "T")]}, [IV]),
    ({"training": (IV, "T")}, [IV]),
    ({"ctgov-intervention:v1|study=" + NCT + "|name=training": [(IV2, "O")], "training": [(IV, "T")]}, [IV2]),
    ({}, None),
    ({"training": []}, None),
    ({"training": [(IV, "T"), (IV2, "O")]}, None),
    ({"training": [(IV,)]}, None),
    ({"training": "bad"}, None),
])
def test_intervention_map_forms(mapping, tested):
    row = comparison_row(make_study(), mapping)
    assert row.get("summary_mapping", {}).get("tested") == tested


def test_reviewed_and_caller_maps_that_conflict_cancel_out(monkeypatch):
    monkeypatch.setattr(rules, "reviewed_interventions", lambda: {"training": [(IV2, "O")]})
    assert "summary_mapping" not in comparison_row(make_study(), {"training": [(IV, "T")]})
    assert comparison_row(make_study(), {"training": [(IV2, "O")]})["summary_mapping"]["tested"] == [IV2]
    assert comparison_row(make_study(), {})["summary_mapping"]["tested"] == [IV2]


# --- analysis semantics ---------------------------------------------------------------

def test_package_and_background_components_in_summary():
    study = make_study()
    module = study["protocolSection"]["armsInterventionsModule"]
    module["interventions"] = [
        {"name": "training", "type": "BEHAVIORAL", "armGroupLabels": ["Training", "Control"]},
        {"name": "coaching", "type": "BEHAVIORAL", "armGroupLabels": ["Training"]},
        {"name": "mentoring", "type": "BEHAVIORAL", "armGroupLabels": ["Training"]}]
    mapping = {"training": [(IV, "T")], "coaching": [("https://example.invalid/iv/A", "A")],
               "mentoring": [("https://example.invalid/iv/B", "B")]}
    summary = comparison_row(study, mapping)["summary_mapping"]
    assert (summary["tested"], summary["comparator"], summary["background"], summary["package"]) == (
        ["https://example.invalid/iv/A", "https://example.invalid/iv/B"], [], [IV], True)


@pytest.mark.parametrize("edit,reason", [
    ({"statisticalComment": "Treatment interaction"}, "Source describes an unsupported interaction estimand"),
    ({"statisticalMethod": "Wilcoxon"}, "Statistical method has no reviewed estimand contract"),
    ({"estimateComment": "see appendix"},
     "Estimate/test commentary or non-inferiority context has no reviewed estimand contract"),
])
def test_unsupported_estimands_are_displayed_but_not_summarised(edit, reason):
    study = make_study()
    outcome_of(study)["analyses"][0].update(edit)
    result = rules.interpret(study, {"training": [(IV, "T")]})
    row = result["rows"][-1]
    assert (row["comparison"]["semantics"], row["comparison"]["reason"], "summary_mapping" in row) == (
        "unsupported", reason, False)
    assert result["coverage"][-1]["reason"] == reason


def test_unknown_parameter_type_has_no_orientation_or_unit():
    study = make_study()
    outcome_of(study)["analyses"][0]["paramType"] = "Geometric Thing"
    row = comparison_row(study)
    assert (row["unit"], row["comparison"]["orientation"], row["comparison"]["statistic"], row["direction"]) == (
        "unsupported", None, None, "unknown/unsupported")
    assert row["comparison"]["ordered_groups"] == []


def test_ratio_uses_its_named_quantity_and_orientation():
    study = make_study()
    outcome_of(study)["analyses"][0].update(paramType="Odds Ratio", paramValue="1.5",
                                            groupDescription="Control / Training")
    row = comparison_row(study)
    assert (row["unit"], row["summary_mapping"]["effect_multiplier"], row["comparison"]["quantity"]) == (
        "odds ratio", -1, "Odds Ratio of hba1c")


def test_multiple_classes_make_analysis_scope_unclear():
    study = make_study()
    outcome_of(study)["classes"].append({"title": "Second", "categories": [{"measurements": []}]})
    row = comparison_row(study)
    assert (row["comparison"]["semantics"], row["comparison"]["reason"], "summary_mapping" in row) == (
        "unsupported", "Analysis-to-class/category scope is not explicit", False)


def test_unmapped_group_leaves_context_unresolved():
    row = comparison_row(make_study(), {})
    assert (row["comparison"]["context"]["mapping_status"], "attribution" in row["comparison"]) == ("unresolved", False)


def test_unknown_analysis_group_id_does_not_crash():
    study = make_study()
    outcome_of(study)["analyses"][0]["groupIds"] = ["G1", "G9"]
    row = comparison_row(study)
    assert (row["comparison"]["orientation"], row["comparison"]["context"]["groups"][1]) == (None, None)


# --- interaction ----------------------------------------------------------------------

def interaction_study(**analysis_over):
    study = make_study(classes=[
        {"title": "Baseline", "categories": [{"measurements": [{"groupId": "G1", "value": "7.0"}]}]},
        {"title": "Week 12", "categories": [{"measurements": [{"groupId": "G1", "value": "7.2"}]}]}])
    analysis = outcome_of(study)["analyses"][0]
    analysis.update(paramType="Mean Difference (Net)", statisticalMethod="Mixed models analysis",
                    statisticalComment="Treatment-by-time interaction: change from Baseline to Week 12.")
    analysis.update(analysis_over)
    return study


def test_reviewed_interaction_is_displayable_but_not_a_summary():
    result = rules.interpret(interaction_study(), {"training": [(IV, "T")]})
    row = result["rows"][-1]
    comparison = row["comparison"]
    assert (comparison["estimand"], comparison["semantics"], comparison["displayable"],
            comparison["summary_eligible"], comparison["time_scope"], comparison["orientation"]) == (
        "interaction", "explicit", True, False, "baseline to week 12", "forward")
    assert comparison["model_context"] == (
        "Mixed models analysis · Treatment-by-time interaction: change from Baseline to Week 12.")
    assert (row["direction"], "summary_mapping" in row, row["unit"]) == ("unknown/unsupported", False, "%")
    assert result["coverage"][-1]["reason"] == (
        "Reported interaction is displayable but excluded from effect-direction summaries and ranking")


def test_unreviewed_interaction_carries_the_contract_reason():
    row = comparison_row(interaction_study(statisticalMethod="t-test"))
    assert (row["comparison"]["semantics"], row["comparison"]["reason"], "displayable" in row["comparison"]) == (
        "unsupported", "Model/test context does not meet the reviewed mixed-model interaction contract", False)


# --- contracts, scoped identity -------------------------------------------------------

def test_reviewed_analysis_display_overrides_context_and_unit(monkeypatch):
    display = {"0": {"source_param_type": "Mean Difference", "model_context": "Reviewed context",
                     "limitations": "Reviewed limitation", "unit": "mmol/mol"}}
    monkeypatch.setattr(contracts, "context_contract", lambda study, outcome: {"analysis_display": display})
    row = comparison_row(make_study())
    comparison = row["comparison"]
    assert (comparison["displayable"], comparison["summary_eligible"], comparison["model_context"],
            comparison["reason"], row["unit"], "summary_mapping" in row) == (
        True, False, "Reviewed context", "Reviewed limitation", "mmol/mol", False)
    assert comparison["context"]["adjustment"] == "Reviewed context"


def test_analysis_display_for_other_parameter_type_is_ignored(monkeypatch):
    display = {"0": {"source_param_type": "Odds Ratio", "model_context": "x", "limitations": "y", "unit": "z"}}
    monkeypatch.setattr(contracts, "context_contract", lambda study, outcome: {"analysis_display": display})
    assert comparison_row(make_study())["unit"] == "%"


def test_contract_group_component_names_pin_the_result_group(monkeypatch):
    names = {"G1": ["training"]}
    monkeypatch.setattr(contracts, "context_contract", lambda study, outcome: {"group_component_names": names})
    study = make_study()
    study["protocolSection"]["armsInterventionsModule"]["armGroups"][0]["label"] = "Other label"
    assert comparison_row(study)["summary_mapping"]["tested"] == [IV]
    names["G1"] = ["training", "missing"]
    assert "summary_mapping" not in comparison_row(study)


@pytest.mark.parametrize("contract_kind,expected", [
    ("within_arm_change", "within_arm_change"), ("arm_level", "arm_level"),
    ("reported_arm_measurement", "reported_arm_measurement"), ("bogus", "arm_level")])
def test_contract_arm_kind_is_used_only_when_known(monkeypatch, contract_kind, expected):
    monkeypatch.setattr(contracts, "context_contract", lambda study, outcome: {"arm_kind": contract_kind})
    row = rules.interpret(make_study(analyses=[]), {})["rows"][0]
    assert row["comparison"]["kind"] == expected


def test_parent_contextual_identity_requires_scoped_cell_identity(monkeypatch):
    monkeypatch.setattr(rules, "contextual_measure", lambda sid, outcome: dict(HAZ_RULE))
    result = rules.interpret(make_study(analyses=[]), {})
    assert result["rows"] == []
    assert [c["reason"] for c in result["coverage"]] == ["Missing or conflicting scoped Indicator identity"] * 2
    assert result["status"] == "unsupported"


def test_parent_contextual_identity_with_scoped_cell(monkeypatch):
    monkeypatch.setattr(rules, "contextual_measure", lambda sid, outcome: dict(HAZ_RULE))
    monkeypatch.setattr(rules, "scoped_measure", lambda sid, outcome, ci, ki: dict(HAZ_RULE))
    rows = rules.interpret(make_study(analyses=[], classes=[
        {"title": "Change from baseline", "categories": [{"measurements": [{"groupId": "G1", "value": "4"}]}]}]),
        {})["rows"]
    assert [(r["indicator"], r["unit"], r["comparison"]["kind"], r["measure_definition"], r["scope_notes"])
            for r in rows] == [("https://example.invalid/ind/Scoped", "points", "within_arm_change", "Defined", ["note"])]


def test_scoped_identity_blocks_outcome_level_analyses(monkeypatch):
    monkeypatch.setattr(rules, "has_scoped_identity", lambda *args: True)
    monkeypatch.setattr(rules, "scoped_measure", lambda sid, outcome, ci, ki: dict(HAZ_RULE))
    study = make_study()
    result = rules.interpret(study, {})
    assert [r["comparison"]["kind"] for r in result["rows"]] == ["reported_arm_measurement"] * 2
    assert result["coverage"] == [{
        "locator": BASE + "/analyses/0", "title": "HbA1c", "status": "unsupported_analysis",
        "source_analysis": outcome_of(study)["analyses"][0],
        "reason": "Outcome-level analysis has no unambiguous parent Indicator identity; "
                  "scoped measurements do not assign its contrast"}]


def test_scoped_identity_without_any_cell_rule_is_unsupported(monkeypatch):
    monkeypatch.setattr(rules, "has_scoped_identity", lambda *args: True)
    result = rules.interpret(make_study(analyses=[]), {})
    assert (result["rows"], [c["reason"] for c in result["coverage"]][0]) == (
        [], "Unsupported or ambiguous measure/unit semantics")
