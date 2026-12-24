import copy
import importlib

import pytest
from rdflib import RDF, Graph, Literal, URIRef
from rdflib.namespace import SKOS

importlib.import_module("scripts.query_v2")
xw = importlib.import_module("result_crosswalk")
ctgov = importlib.import_module("ctgov_results")

F, R, U, P, D, C = xw.F, xw.R, xw.U, xw.P, xw.D, xw.C
BASE = "https://example.invalid/x/"
NCT = "NCT99999991"
STUDY = "https://universalevidence.com/studies/ctgov/" + NCT
SOURCE = "https://clinicaltrials.gov/api/v2/studies/" + NCT
STATE = "https://example.invalid/state/Stunting"
IND = "https://example.invalid/ind/HAZ"
SUBJECT = "https://example.invalid/subject/Child"
OUTCOME_PTR = "/resultsSection/outcomeMeasuresModule/outcomeMeasures/0"
ARM = "/classes/0/categories/0/measurements/"


def node(name):
    return URIRef(BASE + name)


def put(g, n, **fields):
    for key, value in fields.items():
        g.add((n, F[key], value if isinstance(value, (URIRef, Literal)) else Literal(value)))


def payload():
    outcome = {
        "title": "Height-for-age z-score", "unitOfMeasure": "z-score", "paramType": "MEAN",
        "dispersionType": "Standard Deviation", "timeFrame": "6 months", "populationDescription": "All children",
        "denoms": [{"units": "Participants", "counts": [{"groupId": "G1", "value": "10"}]}],
        "groups": [{"id": "G1", "title": "Arm one"}, {"id": "G2", "title": "Arm two"}],
        "classes": [{"title": "Endline", "denoms": [{"units": "Participants", "counts": [{"groupId": "G1", "value": "9"}]}],
                     "categories": [{"title": "All", "measurements": [
                         {"groupId": "G1", "value": "1.5", "spread": "0.3"},
                         {"groupId": "G2", "value": "1.0", "spread": "0.2"}]}]}],
        "analyses": [{"groupIds": ["G1", "G2"], "paramType": "Mean Difference", "paramValue": "0.5",
                      "ciPctValue": "95", "ciLowerLimit": "0.1", "ciUpperLimit": "0.9", "pValue": "0.01",
                      "statisticalMethod": "ANCOVA"}]}
    return {"protocolSection": {"identificationModule": {"nctId": NCT},
                                "designModule": {"designInfo": {"allocation": "RANDOMIZED"}}},
            "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [outcome]}}}


def outcome_of(data):
    return data["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"][0]


ARM_FIELDS = dict(measure="/title", value="/value", population="/populationDescription", denominators="/denoms",
                  class_denominators="/denoms", unit="/unitOfMeasure", timing="/timeFrame", class_title="/title",
                  group_id="/groupId", statistic="/paramType", dispersion_type="/dispersionType", spread="/spread")
ANALYSIS_FIELDS = dict(measure="/title", value="/paramValue", population="/populationDescription",
                       denominators="/denoms", timing="/nowhere", model="/statisticalMethod", group_ids="/groupIds",
                       p_value="/pValue", confidence_level="/ciPctValue", lower="/ciLowerLimit", upper="/ciUpperLimit")
INTERP = {"quantity": "haz difference", "semantics": "explicit", "statistic": "difference",
          "orientation": "forward", "scale": "identity"}


def add_study_mapping(g, data, sm="sm", stale=False):
    outcome = outcome_of(data)
    fingerprint = ctgov.digest(ctgov.semantic_context(data, outcome))
    put(g, node(sm), source_kind="ctgov-json", record_id=NCT, outcome_pointer=OUTCOME_PTR, study=URIRef(STUDY),
        subject=URIRef(SUBJECT), source=SOURCE, context_sha256="stale" if stale else fingerprint)


def add_group(g, name, source_id, comps, complete=True):
    n = node(name)
    g.add((n, RDF.type, P.InterventionGroup))
    put(g, n, study_mapping=node("sm"), assigned_components_complete=Literal(complete), source_group_id=source_id)
    for c in comps:
        g.add((n, P.intervention, node("comp/" + c)))
    return n


def add_extractor(g, name, kind, fields, **extra):
    put(g, node(name), kind=kind, **{**fields, **extra})


def add_mapping(g, name, extractor, interp="interp", **fields):
    m = node(name)
    g.add((m, RDF.type, R.ResultMapping))
    put(g, m, study_mapping=node("sm"), extractor=node(extractor), interpretation=node(interp),
        indicator=URIRef(IND), state=URIRef(STATE), **fields)
    return m


def arm_crosswalk(data=None, kind="arm_level", preserve=False, extra_interp=None):
    data = data or payload()
    g = Graph()
    add_study_mapping(g, data)
    put(g, node("interp"), **{**INTERP, **(extra_interp or {})})
    add_extractor(g, "ex", kind, ARM_FIELDS, **({"preserve_summary_metadata": "true"} if preserve else {}))
    add_group(g, "g1", "G1", ["a"])
    add_group(g, "g2", "G2", ["b"])
    for name, i, grp in (("m1", 0, "g1"), ("m2", 1, "g2")):
        add_mapping(g, name, "ex", selector=ARM + str(i), class_pointer="/classes/0", group=node(grp))
    return g, data


def run(g, data):
    return xw.execute(g, {NCT: data}, Graph())


def by_mapping(records):
    return {r["mapping"].rsplit("/", 1)[1]: r for r in records}


# --- arm_level ----------------------------------------------------------------------

def test_arm_level_records_carry_source_context_without_summary_metadata():
    g, data = arm_crosswalk()
    records = by_mapping(run(g, data))
    r = records["m1"]
    assert (r["kind"], r["value"], r["unit"]) == ("arm_level", "1.5", "z-score")
    assert r["source_result"] == SOURCE + "#" + OUTCOME_PTR + ARM + "0"
    assert r["source_version"] == ctgov.digest(data)
    assert (r["measure"], r["population"]) == ("Height-for-age z-score", "All children")
    assert r["timing"] == {"source": "6 months", "class": "Endline"}
    assert r["uncertainty"] == {"spread": "0.3"}
    assert (r["denominators"], r["class_denominators"]) == (
        outcome_of(data)["denoms"], outcome_of(data)["classes"][0]["denoms"])
    assert r["groups"] == [{"id": str(node("g1")), "components": [str(node("comp/a"))], "complete": True}]
    assert not {"statistic", "category", "allocation"} & set(r)
    assert (r["numerically_usable"], r["direction"]) == (True, "unknown/unsupported")
    assert r["numerical_validation"]["dispersion"] == {"status": "valid", "reason": None}


def test_arm_level_preserve_summary_metadata_adds_context():
    g, data = arm_crosswalk(preserve=True)
    r = by_mapping(run(g, data))["m2"]
    assert (r["statistic"], r["dispersion_type"], r["category"], r["allocation"]) == (
        "MEAN", "Standard Deviation", "All", "RANDOMIZED")


def test_changed_api_context_requires_review():
    g, data = arm_crosswalk()
    changed = copy.deepcopy(data)
    outcome_of(changed)["unitOfMeasure"] = "cm"
    with pytest.raises(ValueError, match="API semantic context changed"):
        run(g, changed)
    changed = copy.deepcopy(data)
    outcome_of(changed)["classes"][0]["categories"][0]["measurements"][0]["value"] = "9.9"
    assert by_mapping(run(g, changed))["m1"]["value"] == "9.9"


def test_unresolvable_pointer_and_selector_fail():
    g, data = arm_crosswalk()
    g.set((node("sm"), F.outcome_pointer, Literal("/resultsSection/missing")))
    with pytest.raises(ValueError, match="API semantic context changed"):
        run(g, data)
    g, data = arm_crosswalk()
    g.set((node("m1"), F.selector, Literal(ARM + "7")))
    with pytest.raises(ValueError, match="Result selector no longer resolves"):
        run(g, data)


def test_group_mismatch_between_measurement_and_mapping():
    g, data = arm_crosswalk()
    g.set((node("m1"), F.group, node("g2")))
    with pytest.raises(ValueError, match="Group mismatch"):
        run(g, data)


def test_source_must_match_requested_record_and_validate():
    g, data = arm_crosswalk()
    with pytest.raises(ValueError, match="Source study identity mismatch"):
        xw.execute(g, {NCT: {**data, "protocolSection": {"identificationModule": {"nctId": "NCT99999993"}}}}, Graph())
    with pytest.raises(KeyError):
        xw.execute(g, {}, Graph())


def test_group_source_pointer_must_resolve_to_declared_group():
    g, data = arm_crosswalk()
    put(g, node("g1"), source_group_pointer="/groups/0")
    records = by_mapping(run(g, data))
    assert records["m1"]["groups"][0]["source_context"] == {"id": "G1", "title": "Arm one"}
    g.set((node("g1"), F.source_group_pointer, Literal("/groups/1")))
    with pytest.raises(ValueError, match="Source group changed"):
        run(g, data)


def test_iqr_dispersion_valid_and_invalid():
    data = payload()
    outcome_of(data)["dispersionType"] = "Inter-Quartile Range"
    meas = outcome_of(data)["classes"][0]["categories"][0]["measurements"]
    meas[0].update(lowerLimit="1.0", upperLimit="2.0")
    meas[1].update(lowerLimit="3.0", upperLimit="2.0")
    g, _ = arm_crosswalk(data, preserve=True)
    records = by_mapping(run(g, data))
    assert records["m1"]["numerical_validation"]["dispersion"] == {
        "status": "valid", "reason": "Source IQR; not a confidence interval"}
    assert records["m2"]["numerical_validation"]["dispersion"]["status"] == "invalid"
    assert (records["m1"]["numerically_usable"], records["m2"]["numerically_usable"]) == (True, False)
    assert records["m1"]["dispersion_type"] == "Inter-Quartile Range"


def test_iqr_requires_value_inside_limits():
    data = payload()
    outcome_of(data)["dispersionType"] = "Inter-Quartile Range"
    meas = outcome_of(data)["classes"][0]["categories"][0]["measurements"]
    meas[0].update(lowerLimit="1.6", upperLimit="2.0")
    g, _ = arm_crosswalk(data, preserve=True)
    assert by_mapping(run(g, data))["m1"]["numerical_validation"]["dispersion"]["status"] == "invalid"


# --- source_comparison ----------------------------------------------------------------

def comparison_crosswalk(data=None):
    data = data or payload()
    g = Graph()
    add_study_mapping(g, data)
    put(g, node("interp"), **{**INTERP, "kind": "source_comparison"})
    add_extractor(g, "ex", "source_comparison", ANALYSIS_FIELDS)
    add_group(g, "g1", "G1", ["a"])
    add_group(g, "g2", "G2", ["b"])
    g.add((node("cmp"), P.interventionGroup, node("g1")))
    g.add((node("cmp"), P.comparatorGroup, node("g2")))
    add_mapping(g, "m", "ex", selector="/analyses/0", comparison=node("cmp"))
    return g, data


def test_source_comparison_record():
    g, data = comparison_crosswalk()
    (r,) = run(g, data)
    assert (r["kind"], r["value"], r["unit"], r["model"]) == ("source_comparison", "0.5", None, "ANCOVA")
    assert r["timing"] == "6 months"
    assert r["source_group_ids"] == ["G1", "G2"]
    assert r["uncertainty"] == {"pValue": "0.01", "ciPctValue": "95", "ciLowerLimit": "0.1", "ciUpperLimit": "0.9"}
    assert r["numerical_validation"]["confidence_interval"]["status"] == "valid"
    assert (r["numerically_usable"], r["direction"]) == (True, "increase")
    assert (r["left_only"], r["right_only"], r["shared_components"]) == (
        [str(node("comp/a"))], [str(node("comp/b"))], [])


def test_source_comparison_group_ids_must_match_mapped_groups():
    g, data = comparison_crosswalk()
    g.set((node("g2"), F.source_group_id, Literal("G3")))
    with pytest.raises(ValueError, match="Analysis group mismatch"):
        run(g, data)


def test_unsupported_extractor_kind():
    g, data = comparison_crosswalk()
    g.set((node("ex"), F.kind, Literal("magic")))
    with pytest.raises(ValueError, match="Unsupported extractor"):
        run(g, data)


# --- derived_comparison ---------------------------------------------------------------

def derived_crosswalk(preserve=False, formula="left - right", operand_statistic=None, swap=False, data=None):
    g, data = arm_crosswalk(data, preserve=preserve)
    interp = {**INTERP, "kind": "derived_comparison", "formula": formula, "unit": "operand-unit",
              "limitations": "descriptive only"}
    if operand_statistic:
        interp["operand_statistic"] = operand_statistic
    put(g, node("dinterp"), **interp)
    add_extractor(g, "dex", "derived_comparison", {})
    g.add((node("cmp"), P.interventionGroup, node("g2" if swap else "g1")))
    g.add((node("cmp"), P.comparatorGroup, node("g1" if swap else "g2")))
    add_mapping(g, "d", "dex", interp="dinterp", left=node("m1"), right=node("m2"), comparison=node("cmp"))
    return g, data


def derived(records):
    return by_mapping(records)["d"]


def test_derived_comparison_subtracts_operands():
    g, data = derived_crosswalk()
    r = derived(run(g, data))
    assert (r["value"], r["unit"], r["timing"]) == ("0.5", "z-score", {"source": "6 months", "class": "Endline"})
    assert r["operands"] == [SOURCE + "#" + OUTCOME_PTR + ARM + "0", SOURCE + "#" + OUTCOME_PTR + ARM + "1"]
    assert r["limitations"] == "descriptive only"
    assert (r["numerically_usable"], r["direction"]) == (True, "increase")
    assert r["uncertainty"] == {} and "operand_uncertainty" not in r
    assert r["source_version"] == ctgov.digest(data)


def test_derived_comparison_rejects_unsupported_formula_and_reversed_operands():
    g, data = derived_crosswalk(formula="left + right")
    with pytest.raises(ValueError, match="Unsupported formula"):
        run(g, data)
    g, data = derived_crosswalk(swap=True)
    with pytest.raises(ValueError, match="Reversed comparison operands"):
        run(g, data)


def test_derived_comparison_rejects_incompatible_operands():
    g, data = derived_crosswalk()
    g.set((node("m2"), F.indicator, URIRef("https://example.invalid/ind/Other")))
    with pytest.raises(ValueError, match="Incompatible operands"):
        run(g, data)


def test_derived_comparison_with_operand_statistic_adds_summary_caveats():
    g, data = derived_crosswalk(preserve=True, operand_statistic="MEAN")
    r = derived(run(g, data))
    assert r["statistic"] == "difference of means"
    assert r["effect_scope"].startswith("descriptive unadjusted between-group contrast")
    assert r["operand_uncertainty"] == [{"spread": "0.3"}, {"spread": "0.2"}]
    assert r["operand_dispersion_types"] == ["Standard Deviation", "Standard Deviation"]
    assert len(r["operand_class_denominators"]) == 2
    assert r["direction_caveat"].startswith("Direction of the mapped indicator only")


def test_derived_comparison_operand_statistic_must_match():
    g, data = derived_crosswalk(preserve=True, operand_statistic="MEDIAN")
    with pytest.raises(ValueError, match="Incompatible summary statistics or result kinds"):
        run(g, data)
    g, data = derived_crosswalk(operand_statistic="MEAN")
    with pytest.raises(ValueError, match="Incompatible summary statistics or result kinds"):
        run(g, data)


def test_derived_comparison_requires_same_category():
    data = payload()
    outcome_of(data)["classes"][0]["categories"].append({"title": "Other", "measurements": [
        {"groupId": "G2", "value": "1.0", "spread": "0.2"}]})
    g, data = derived_crosswalk(preserve=True, operand_statistic="MEAN", data=data)
    assert derived(run(g, data))["value"] == "0.5"
    g.set((node("m2"), F.selector, Literal("/classes/0/categories/1/measurements/0")))
    with pytest.raises(ValueError, match="Incompatible category or population"):
        run(g, data)


def test_derived_comparison_requires_same_population():
    g, data = derived_crosswalk(preserve=True, operand_statistic="MEAN")
    g.set((node("ex"), F.population, Literal("/title")))
    r = derived(run(g, data))
    assert r["value"] == "0.5"
    g.add((node("m2"), F.extractor, node("ex2")))
    g.remove((node("m2"), F.extractor, node("ex")))
    add_extractor(g, "ex2", "arm_level", {**ARM_FIELDS, "population": "/unitOfMeasure"}, preserve_summary_metadata="true")
    with pytest.raises(ValueError, match="Incompatible category or population"):
        run(g, data)


def test_derived_comparison_operand_without_usable_value_yields_no_value():
    data = payload()
    outcome_of(data)["classes"][0]["categories"][0]["measurements"][1]["value"] = "n/a"
    g, _ = derived_crosswalk()
    add_study_mapping(g, data)
    g.set((node("sm"), F.context_sha256, Literal(ctgov.digest(ctgov.semantic_context(data, outcome_of(data))))))
    r = derived(xw.execute(g, {NCT: data}, Graph()))
    assert r["value"] is None
    assert (r["numerically_usable"], r["direction"]) == (False, "unknown/unsupported")


def test_cyclic_and_undefined_derived_operands():
    g, data = derived_crosswalk()
    g.set((node("d"), F.left, node("d")))
    with pytest.raises(ValueError, match="Cyclic derived operands"):
        run(g, data)
    g, data = derived_crosswalk()
    g.set((node("d"), F.left, node("not-a-mapping")))
    with pytest.raises(ValueError, match="Undefined result mapping"):
        run(g, data)


# --- to_rdf ---------------------------------------------------------------------------

def test_to_rdf_projects_api_derived_record():
    g, data = derived_crosswalk()
    records = run(g, data)
    out = xw.to_rdf([derived(records)])
    node_ = URIRef(str(node("d")) + "/resolved")
    doc = URIRef(SOURCE + "#sha256-" + ctgov.digest(data))
    assert set(out.objects(node_, RDF.type)) == {U.OutcomeMeasurement}
    assert set(out.objects(node_, U.value)) == {Literal(xw.number("0.5"))}
    assert set(out.objects(node_, U.outcomeStatus)) == {Literal("reported")}
    assert set(out.objects(node_, xw.Namespace("http://www.w3.org/ns/prov#").wasDerivedFrom)) == {doc}
    assert set(out.objects(doc, D.hasVersion)) == {Literal(ctgov.digest(data))}
    assert set(out.objects(node_, D.isPartOf)) == {node("cmp")}
    assert set(out.objects(node("cmp"), P.interventionGroup)) == {node("g1")}
    assert set(out.objects(node("g1"), P.intervention)) == {node("comp/a")}
    assert len(set(out.objects(node_, U.sourceLocator))) == 2
    assert set(out.objects(node_, U.unit)) == {Literal("z-score")}
    assert set(out.objects(URIRef(IND), U.measures)) == {URIRef(STATE)}
    assert len(set(out.objects(node_, U.contextualIndicator))) == 1


def test_to_rdf_adds_taxonomy_labels_and_notes_missing_values():
    g, data = derived_crosswalk()
    tax = Graph()
    tax.add((URIRef(IND), SKOS.prefLabel, Literal("HAZ label")))
    tax.add((URIRef("https://example.invalid/other"), SKOS.prefLabel, Literal("excluded")))
    record = dict(derived(run(g, data)), value=None, numerically_usable=False)
    out = xw.to_rdf([record], taxonomy=tax)
    assert set(out.objects(URIRef(IND), SKOS.prefLabel)) == {Literal("HAZ label")}
    assert (URIRef("https://example.invalid/other"), SKOS.prefLabel, None) not in out
    text = list(out.objects(URIRef(str(node("d")) + "/resolved"), U.result_text))
    assert text == [Literal("No usable numerical effect estimate; retain source analysis and validation details.")]
    assert not list(out.objects(URIRef(str(node("d")) + "/resolved"), U.value))
