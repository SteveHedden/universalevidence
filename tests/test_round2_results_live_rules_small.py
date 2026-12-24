import importlib

import pytest

importlib.import_module("scripts.query_v2")
rules = importlib.import_module("live_result_rules")
ctgov = importlib.import_module("ctgov_results")

P = rules.PREFIX


# --- measure_rule ---------------------------------------------------------------------

def test_measure_rule_height_for_age():
    assert rules.measure_rule({"title": "Height-for-age z-score", "unitOfMeasure": "Z-Score"}) == {
        "indicator": P + "vocab/indicators/HeightForAgeZScore", "label": "Height-for-age z-score",
        "states": [P + "vocab/states/Stunting", P + "vocab/states/ChildGrowth"], "unit": "z-score",
        "quantity": "height-for-age z-score", "change": False}


@pytest.mark.parametrize("title,unit,indicator,out_unit", [
    ("Length for age z score (LAZ)", "standard deviations", "HeightForAgeZScore", "z-score"),
    ("HAZ", "SD", "HeightForAgeZScore", "z-score"),
    ("Systolic blood pressure (SBP)", "mmHg", "BloodPressureMeasurement", "mmHg"),
    ("Blood pressure", "millimeters of mercury", "BloodPressureMeasurement", "mmHg"),
    ("HbA1c", "%", "GlycemicControl", "%"),
    ("Hemoglobin A1c (HbA1c)", "percentage of hemoglobin", "GlycemicControl", "%"),
])
def test_measure_rule_known_measures(title, unit, indicator, out_unit):
    result = rules.measure_rule({"title": title, "unitOfMeasure": unit})
    assert (result["indicator"], result["unit"]) == (P + "vocab/indicators/" + indicator, out_unit)


@pytest.mark.parametrize("outcome", [
    {"title": "Height-for-age z-score", "unitOfMeasure": "cm"},
    {"title": "Height-for-age z-score"},
    {"title": "Weight-for-age z-score", "unitOfMeasure": "z-score"},
    {"unitOfMeasure": "z-score"},
    {"title": "Height-for-age z-score at 6 months", "unitOfMeasure": "z-score"},
    {},
])
def test_measure_rule_rejects_unknown_titles_or_units(outcome):
    assert rules.measure_rule(outcome) is None


@pytest.mark.parametrize("title,quantity", [
    ("Change from baseline in HbA1c", "hba1c"),
    ("  Change in  HbA1c ", "hba1c"),
    ("Change from baseline in HbA1c over 6 months from enrollment to end of study.", "hba1c"),
    ("Change in HbA1c over 12 month from enrollment to end of study", "hba1c"),
])
def test_measure_rule_change_titles(title, quantity):
    result = rules.measure_rule({"title": title, "unitOfMeasure": "%"})
    assert (result["change"], result["quantity"]) == (True, quantity)


def test_measure_rule_period_suffix_only_stripped_for_change_titles():
    suffix = " over 6 months from enrollment to end of study"
    assert rules.measure_rule({"title": "HbA1c" + suffix, "unitOfMeasure": "%"}) is None


# --- validate_protocol ----------------------------------------------------------------

def protocol(**module):
    return {"protocolSection": {"armsInterventionsModule": module}}


def test_validate_protocol_accepts_absent_or_wellformed_modules():
    rules.validate_protocol({})
    rules.validate_protocol(protocol())
    rules.validate_protocol(protocol(
        armGroups=[{"label": "A", "type": "EXPERIMENTAL", "description": "d", "interventionNames": ["x"]}],
        interventions=[{"name": "x", "type": "DRUG", "description": "d", "armGroupLabels": ["A"], "otherNames": []}]))


@pytest.mark.parametrize("module,message", [
    ({"armGroups": None}, "armsInterventionsModule/armGroups: expected an array of objects"),
    ({"armGroups": "A"}, "armsInterventionsModule/armGroups: expected an array of objects"),
    ({"interventions": ["x"]}, "armsInterventionsModule/interventions: expected an array of objects"),
    ({"armGroups": [{"label": 3}]}, "armGroups/0/label: expected text"),
    ({"armGroups": [{"type": None}]}, "armGroups/0/type: expected text"),
    ({"armGroups": [{"interventionNames": "x"}]}, "armGroups/0/interventionNames: expected an array of text"),
    ({"armGroups": [{}, {"interventionNames": [1]}]}, "armGroups/1/interventionNames: expected an array of text"),
    ({"interventions": [{"name": None}]}, "interventions/0/name: expected text"),
    ({"interventions": [{"armGroupLabels": [{}]}]}, "interventions/0/armGroupLabels: expected an array of text"),
    ({"interventions": [{"otherNames": "x"}]}, "interventions/0/otherNames: expected an array of text"),
])
def test_validate_protocol_rejections(module, message):
    with pytest.raises(ctgov.SourceDataError) as caught:
        rules.validate_protocol(protocol(**module))
    assert str(caught.value) == message


def test_validate_protocol_does_not_apply_intervention_keys_to_arms():
    rules.validate_protocol(protocol(armGroups=[{"armGroupLabels": "not checked", "name": 4}]))


# --- unsupported_estimand -------------------------------------------------------------

TITLE = "Height-for-age z-score"


def estimand(outcome=None, analysis=None):
    return rules.unsupported_estimand({"title": TITLE, **(outcome or {})}, analysis or {})


def test_estimand_plain_analysis_is_pairwise():
    assert estimand() == ("pairwise", None)
    assert estimand(analysis={"statisticalComment": "Adjusted for baseline value", "statisticalMethod": "ANCOVA"}) == (
        "pairwise", None)
    assert estimand({"description": TITLE.upper()}) == ("pairwise", None)


@pytest.mark.parametrize("where,text,label", [
    ("statisticalComment", "Treatment interaction", "interaction"),
    ("statisticalMethod", "Effect modification model", "interaction"),
    ("description", "Moderation by sex", "interaction"),
    ("statisticalComment", "Correlated outcomes", "association"),
    ("statisticalMethod", "Observational comparison", "association"),
    ("statisticalMethod", "log-linear model", "transformed"),
    ("statisticalComment", "Reverse-coded scale", "transformed"),
    ("paramType", "Standardized coefficient", "transformed"),
])
def test_estimand_labels_from_free_text(where, text, label):
    outcome = {"description": text} if where == "description" else None
    analysis = None if where == "description" else {where: text}
    assert estimand(outcome, analysis) == (label, "Source describes an unsupported " + label + " estimand")


@pytest.mark.parametrize("analysis", [
    {"estimateComment": "see appendix"}, {"pValueComment": "two-sided"}, {"nonInferiorityComment": "margin 0.1"},
    {"testedNonInferiority": True}, {"nonInferiorityType": "SUPERIORITY"}])
def test_estimand_commentary_and_non_inferiority_are_unsupported(analysis):
    assert estimand(analysis=analysis) == (
        "unsupported", "Estimate/test commentary or non-inferiority context has no reviewed estimand contract")


def test_estimand_other_descriptions_comments_and_methods_are_unsupported():
    assert estimand({"description": "A different description"}) == (
        "unsupported", "Outcome description requires an explicit reusable estimand rule")
    assert estimand(analysis={"statisticalComment": "Adjusted for site"}) == (
        "unsupported", "Analysis model context requires an explicit reusable estimand rule")
    assert estimand(analysis={"statisticalMethod": "Wilcoxon"}) == (
        "unsupported", "Statistical method has no reviewed estimand contract")
    assert estimand(analysis={"statisticalMethod": "Analysis of Covariance"}) == ("pairwise", None)


# --- presentation_record --------------------------------------------------------------

def test_presentation_record_drops_malformed_interventions_only():
    study = {"hasResults": True, "protocolSection": {"identificationModule": {"nctId": "NCT99999991"},
             "armsInterventionsModule": {"armGroups": [1], "interventions": [{"name": "ok"}, {"name": 3}, "text", {}]}}}
    out = rules.presentation_record(study)
    assert out == {"hasResults": True, "protocolSection": {
        "identificationModule": {"nctId": "NCT99999991"},
        "armsInterventionsModule": {"armGroups": [1], "interventions": [{"name": "ok"}]}}}
    assert study["protocolSection"]["armsInterventionsModule"]["interventions"][1] == {"name": 3}


@pytest.mark.parametrize("module", [None, "text", [], {"interventions": "none"}, {"interventions": None}])
def test_presentation_record_tolerates_malformed_modules(module):
    out = rules.presentation_record({"protocolSection": {"armsInterventionsModule": module}})
    assert out["protocolSection"]["armsInterventionsModule"] == {"interventions": []}


def test_presentation_record_without_protocol():
    assert rules.presentation_record({"x": 1}) == {"x": 1, "protocolSection": {
        "armsInterventionsModule": {"interventions": []}}}


# --- interpret_safely -----------------------------------------------------------------

def test_interpret_safely_returns_interpretation_unchanged(monkeypatch):
    sentinel = {"rows": [], "status": "available"}
    monkeypatch.setattr(rules, "interpret", lambda study, mapping: sentinel)
    assert rules.interpret_safely({}, {}) is sentinel


@pytest.mark.parametrize("error", [ctgov.SourceDataError("bad"), TypeError("bad"), ValueError("bad"),
                                   KeyError("bad"), AttributeError("bad")])
def test_interpret_safely_isolates_data_faults(monkeypatch, error):
    def fail(study, mapping):
        raise error
    monkeypatch.setattr(rules, "interpret", fail)
    out = rules.interpret_safely({}, {})
    assert out == {"rows": [], "status": "invalid_source", "reason": str(error),
                   "error_type": type(error).__name__, "version": rules.VERSION}


def test_interpret_safely_does_not_swallow_programming_errors(monkeypatch):
    def fail(study, mapping):
        raise RuntimeError("bug")
    monkeypatch.setattr(rules, "interpret", fail)
    with pytest.raises(RuntimeError):
        rules.interpret_safely({}, {})


# --- orientation ----------------------------------------------------------------------

def group(title):
    return {"id": "G" + title, "title": title}


@pytest.mark.parametrize("text,statistic,expected", [
    ("Arm A minus Arm B", "difference", "forward"),
    ("arm b MINUS arm a", "difference", "reverse"),
    ("Arm A - Arm B", "difference", "forward"),
    ("Arm B - Arm A", "difference", "reverse"),
    ("Arm A divided by Arm B", "ratio", "forward"),
    ("Arm B / Arm A", "ratio", "reverse"),
    ("Arm A minus Arm B", "ratio", None),
    ("Arm A divided by Arm B", "difference", None),
    ("Arm A versus Arm B", "difference", None),
    ("  Arm   A  minus Arm B ", "difference", "forward"),
    ("", "difference", None),
])
def test_orientation_requires_exact_ordered_statement(text, statistic, expected):
    assert rules.orientation({"groupDescription": text}, [group("Arm A"), group("Arm B")], statistic) == expected


@pytest.mark.parametrize("groups", [
    [], [group("Arm A")], [group("Arm A"), None], [group("Arm A"), group("arm a")], [group(""), group("Arm B")],
    [{"id": "x"}, group("Arm B")], [group("Arm A"), group("Arm B"), group("Arm C")]])
def test_orientation_needs_two_distinct_titled_groups(groups):
    assert rules.orientation({"groupDescription": "Arm A minus Arm B"}, groups, "difference") is None


# --- interaction_contract -------------------------------------------------------------

def interaction_outcome(titles=("Baseline", "Week 12")):
    return {"classes": [{"title": t, "categories": [{"title": ""}]} for t in titles]}


def interaction_analysis(**override):
    return {"groupDescription": "Arm A minus Arm B", "statisticalMethod": "Mixed models analysis",
            "statisticalComment": "Treatment-by-time interaction: change from Baseline to Week 12.", **override}


GROUPS = [group("Arm A"), group("Arm B")]


def test_interaction_contract_accepts_the_reviewed_grammar():
    assert rules.interaction_contract(interaction_outcome(), interaction_analysis(), GROUPS) == (
        "forward", "baseline to week 12", None)
    reverse = interaction_analysis(groupDescription="Arm B - Arm A", statisticalMethod="Mixed-effects model",
                                   nonInferiorityType="SUPERIORITY")
    assert rules.interaction_contract(interaction_outcome(), reverse, GROUPS)[0] == "reverse"


@pytest.mark.parametrize("analysis,outcome,fragment", [
    ({"groupDescription": "between arms"}, None, "ordered group subtraction"),
    ({"statisticalComment": "Treatment effect"}, None, "treatment-by-time change contrast"),
    ({"statisticalComment": "Treatment-by-time interaction: change from Baseline to Baseline."}, None,
     "treatment-by-time change contrast"),
    ({}, interaction_outcome(("Baseline", "Baseline", "Week 12")), "treatment-by-time change contrast"),
    ({}, interaction_outcome(("Baseline",)), "treatment-by-time change contrast"),
    ({}, {"classes": [{"title": "Baseline", "categories": [{"title": "x"}]}, {"title": "Week 12", "categories": [{}]}]},
     "treatment-by-time change contrast"),
    ({"statisticalMethod": "t-test"}, None, "reviewed mixed-model interaction contract"),
    ({"estimateComment": "x"}, None, "reviewed mixed-model interaction contract"),
    ({"nonInferiorityType": "NON_INFERIORITY"}, None, "reviewed mixed-model interaction contract"),
])
def test_interaction_contract_rejections(analysis, outcome, fragment):
    orient, scope, reason = rules.interaction_contract(outcome or interaction_outcome(),
                                                       interaction_analysis(**analysis), GROUPS)
    assert fragment in reason
    assert scope is None or "baseline" in scope


def test_interaction_contract_joins_all_reasons():
    orient, scope, reason = rules.interaction_contract(
        {"classes": []}, {"groupDescription": "x", "statisticalMethod": "t-test"}, GROUPS)
    assert (orient, scope) == (None, None)
    assert reason == ("Source must state ordered group subtraction; group-ID order and \"between\" do not establish direction; "
                      "Source must specify the treatment-by-time change contrast and its two assessment classes; "
                      "Model/test context does not meet the reviewed mixed-model interaction contract")


# --- arm_kind -------------------------------------------------------------------------

@pytest.mark.parametrize("rule,title,expected", [
    ({"change": False}, "anything", "arm_level"),
    ({"change": True}, "anything", "within_arm_change"),
    ({"contextual": True}, "Change from baseline to week 4", "within_arm_change"),
    ({"contextual": True}, "change in score", "within_arm_change"),
    ({"contextual": True, "change": True}, "Baseline", "arm_level"),
    ({"contextual": True}, "Post-intervention", "arm_level"),
    ({"contextual": True}, "post intervention", "arm_level"),
    ({"contextual": True}, "12 Weeks", "arm_level"),
    ({"contextual": True}, "1 year", "arm_level"),
    ({"contextual": True, "change": True}, "", "within_arm_change"),
    ({"contextual": True, "change": True}, None, "within_arm_change"),
    ({"contextual": True, "change": False}, "", "reported_arm_measurement"),
    ({"contextual": True, "change": True}, "Overall", "reported_arm_measurement"),
])
def test_arm_kind(rule, title, expected):
    assert rules.arm_kind(rule, {"title": title}) == expected


def test_orientation_rejects_identical_titles_even_when_text_matches():
    twins = [group("Arm A"), group("arm a")]
    assert rules.orientation({"groupDescription": "arm a minus arm a"}, twins, "difference") is None
