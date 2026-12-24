import hashlib
import importlib
import json

import pytest
from rdflib import RDF, BNode, Graph, Literal, URIRef
from rdflib.namespace import SKOS

importlib.import_module("scripts.query_v2")
rs = importlib.import_module("report_result_semantics")
xw = importlib.import_module("result_crosswalk")
ctgov = importlib.import_module("ctgov_results")

F, R, U, P, A, PROV = xw.F, xw.R, xw.U, xw.P, rs.A, rs.PROV
BASE = "https://example.invalid/x/"
STUDY = "https://universalevidence.com/studies/report/r1"
OTHER_STUDY = "https://universalevidence.com/studies/report/r2"
IND = "https://example.invalid/ind/HAZ"
STATE = "https://example.invalid/state/Stunting"
IV_A, IV_B = "https://example.invalid/iv/A", "https://example.invalid/iv/B"


def node(name):
    return URIRef(BASE + name)


def put(g, n, **fields):
    for key, value in fields.items():
        g.add((n, F[key], value if isinstance(value, (URIRef, Literal)) else Literal(value)))


# --- fixtures ---------------------------------------------------------------------

def evidence_graph(study=STUDY, name="result1", value="0.2", unit="z-score", comparison=None, extra=True):
    g = Graph()
    src = node(name)
    pairs = {U.measurementStudy: URIRef(study), U.ofState: URIRef(STATE), U.ofIndicator: URIRef(IND),
             U.measure: Literal("HAZ"), U.unit: Literal(unit), U.value: Literal(value),
             U.comparison: Literal(json.dumps({"kind": "between-groups"} if comparison is None else comparison)), U.timing: Literal("{}"),
             U.subgroup: Literal("all"), U.measurementStatus: Literal("active"), U.outcomeStatus: Literal("reported")}
    for pred, obj in pairs.items():
        g.add((src, pred, obj))
    if extra:
        g.add((src, U.sourceLocator, node("loc")))
        g.add((src, PROV.wasDerivedFrom, node("doc")))
    return g


def registry_graph():
    g = Graph()
    put(g, node("ex"), kind="local", source=PROV.wasDerivedFrom)
    for key, pred in (("value", U.value), ("unit", U.unit), ("timing", U.timing), ("uncertainty", U.uncertainty),
                      ("subgroup", U.subgroup), ("comparison", U.comparison), ("measure", U.measure)):
        put(g, node("ex"), **{key: pred})
    return g


def interpretation_graph():
    g = Graph()
    put(g, node("interp"), quantity="haz difference", semantics="explicit", kind="source_comparison",
        statistic="difference", orientation="forward", scale="identity")
    return g


def taxonomy_graph():
    g = Graph()
    g.add((URIRef(IND), RDF.type, U.Indicator))
    g.add((URIRef(STATE), RDF.type, U.State))
    g.add((URIRef(IND), U.measures, URIRef(STATE)))
    for iv in (IV_A, IV_B):
        g.add((URIRef(iv), RDF.type, U.Intervention))
    return g


def add_groups(g, sm, suffix="", left=(IV_A,), right=(IV_B,)):
    cmp_ = node("cmp" + suffix)
    for name, concepts, pred in (("g1", left, P.interventionGroup), ("g2", right, P.comparatorGroup)):
        n = node(name + suffix)
        g.add((n, RDF.type, P.InterventionGroup))
        put(g, n, study_mapping=sm, assigned_components_complete=Literal(True))
        for concept in concepts:
            comp = node("comp/" + concept.rsplit("/", 1)[1])
            g.add((n, P.intervention, comp))
            g.add((comp, U.taxonomyConcept, URIRef(concept)))
        g.add((cmp_, pred, n))
    return cmp_


def proposal_graph(evidence=None, study=STUDY, suffix="", selected=True, left=(IV_A,), right=(IV_B,), **mapping_extra):
    evidence = evidence if evidence is not None else evidence_graph(study)
    g = Graph()
    sm, m = node("sm" + suffix), node("m" + suffix)
    src = node("result1" if not suffix else "result1" + suffix)
    context = xw.local_context(evidence, [src])
    g.add((m, RDF.type, R.ResultMapping))
    put(g, sm, source_kind="local-rdf", study=URIRef(study), subject=URIRef("https://example.invalid/subject/Child"),
        source="https://example.invalid/report", context_sha256=ctgov.digest(context))
    cmp_ = add_groups(g, sm, suffix, left, right)
    put(g, m, study_mapping=sm, extractor=node("ex"), interpretation=node("interp"), indicator=URIRef(IND),
        state=URIRef(STATE), source_result=src, comparison=cmp_, selected=Literal(selected), **mapping_extra)
    return g


def validate(proposal=None, evidence=None, taxonomy=None, study=STUDY):
    evidence = evidence if evidence is not None else evidence_graph(study)
    proposal = proposal if proposal is not None else proposal_graph(evidence, study)
    return rs.validate(proposal, evidence, taxonomy or taxonomy_graph(), registry_graph(), interpretation_graph(), study)


# --- sha / fingerprint / closure ------------------------------------------------------

def test_sha_is_file_digest(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"abc")
    assert rs.sha(path) == hashlib.sha256(b"abc").hexdigest()


def test_fingerprint_is_order_independent_and_content_sensitive():
    g = Graph()
    g.add((node("a"), node("p"), Literal("1")))
    g.add((node("b"), node("p"), node("c")))
    h = Graph()
    for t in reversed(list(g)):
        h.add(t)
    expected = hashlib.sha256("\n".join(sorted([
        f"{node('a').n3()} {node('p').n3()} {Literal('1').n3()}",
        f"{node('b').n3()} {node('p').n3()} {node('c').n3()}"])).encode()).hexdigest()
    assert rs.fingerprint(g) == rs.fingerprint(h) == expected
    h.add((node("a"), node("p"), Literal("2")))
    assert rs.fingerprint(h) != expected


def test_fingerprint_rejects_blank_nodes():
    g = Graph()
    g.add((node("a"), node("p"), BNode()))
    with pytest.raises(ValueError, match="Named nodes required"):
        rs.fingerprint(g)


def test_closure_follows_described_uris_only():
    g = Graph()
    g.add((node("root"), node("p"), node("child")))
    g.add((node("root"), node("q"), node("leaf")))
    g.add((node("root"), node("lit"), Literal("x")))
    g.add((node("child"), node("p"), node("root")))
    g.add((node("child"), node("p"), node("grand")))
    g.add((node("grand"), node("p"), Literal("end")))
    g.add((node("unrelated"), node("p"), node("child")))
    out = rs.closure(g, node("root"))
    assert set(out) == set(g) - {(node("unrelated"), node("p"), node("child"))}
    assert set(rs.closure(g, node("absent"))) == set()


# --- validate: success ----------------------------------------------------------------

def test_validate_returns_resolved_rows():
    (row,) = validate()
    assert (row["mapping"], row["study"], row["value"], row["unit"]) == (str(node("m")), STUDY, "0.2", "z-score")
    assert (row["numerically_usable"], row["direction"]) == (True, "increase")
    assert (row["left_only"], row["right_only"]) == ([str(node("comp/A"))], [str(node("comp/B"))])


def test_validate_accepts_unselected_alternative_with_reason():
    evidence = evidence_graph()
    proposal = proposal_graph(evidence, selected=False)
    proposal.add((node("m"), A.selectionReason, Literal("Alternative model")))
    assert len(validate(proposal, evidence)) == 1


def test_validate_accepts_reverse_orientation_and_model_estimand():
    evidence = evidence_graph()
    proposal = proposal_graph(evidence, orientation="reverse", estimand="marginal-effect", model_context="Marginal model")
    assert len(validate(proposal, evidence)) == 1


# --- validate: rejections -------------------------------------------------------------

def reject(message, proposal=None, evidence=None, taxonomy=None):
    with pytest.raises(ValueError, match=message):
        validate(proposal, evidence, taxonomy)


def test_validate_requires_named_nodes_and_mappings():
    proposal = proposal_graph()
    proposal.add((node("sm"), F.subject, BNode()))
    reject("Named nodes required", proposal)
    reject("No result mappings", Graph())


def test_validate_rejects_unsupported_predicates_and_unreachable_triples():
    proposal = proposal_graph()
    proposal.add((node("m"), F.value, Literal("0.2")))
    reject("Unsupported semantic predicate", proposal)
    proposal = proposal_graph()
    proposal.add((node("stray"), RDF.type, P.InterventionGroup))
    reject("Unreachable semantic definitions", proposal)


def test_validate_study_ownership_and_duplicate_selection():
    evidence = evidence_graph()
    proposal = proposal_graph(evidence)
    proposal.set((node("sm"), F.study, URIRef(OTHER_STUDY)))
    reject("Mapping outside owned report study", proposal, evidence)
    proposal = proposal_graph(evidence)
    proposal.set((node("sm"), F.source_kind, Literal("ctgov-json")))
    reject("Mapping outside owned report study", proposal, evidence)
    proposal = proposal_graph(evidence)
    second = proposal_graph(evidence, suffix="2")
    second.set((node("m2"), F.source_result, node("result1")))
    reject("Duplicate finding selection", proposal + second, evidence)


def test_validate_rejects_findings_that_are_not_active_reported_and_provenanced():
    for pred, value in ((U.measurementStatus, "retired"), (U.outcomeStatus, "planned")):
        evidence = evidence_graph()
        evidence.set((node("result1"), pred, Literal(value)))
        reject("absent, inactive or not reported", proposal_graph(evidence), evidence)
    evidence = evidence_graph(extra=False)
    reject("Finding provenance missing", proposal_graph(evidence), evidence)
    evidence = evidence_graph(study=OTHER_STUDY)
    reject("absent, inactive or not reported", proposal_graph(evidence_graph()), evidence)


def test_validate_rejects_unknown_indicator_state_and_link():
    evidence = evidence_graph()
    tax = taxonomy_graph()
    tax.remove((URIRef(IND), RDF.type, None))
    reject("Unknown indicator/State", proposal_graph(evidence), evidence, tax)
    tax = taxonomy_graph()
    tax.remove((URIRef(STATE), RDF.type, None))
    reject("Unknown indicator/State", proposal_graph(evidence), evidence, tax)
    tax = taxonomy_graph()
    tax.remove((URIRef(IND), U.measures, None))
    reject("Missing measured-State link", proposal_graph(evidence), evidence, tax)


def test_validate_requires_between_group_comparison():
    for comparison in ({"kind": "within-group"}, {}):
        evidence = evidence_graph(comparison=comparison)
        reject("cannot be an intervention comparison", proposal_graph(evidence), evidence)


def test_validate_requires_explicit_selection():
    evidence = evidence_graph()
    proposal = proposal_graph(evidence)
    proposal.add((node("m"), F.selected, Literal(False)))
    reject("Explicit reviewed selection required", proposal, evidence)
    proposal = proposal_graph(evidence)
    proposal.set((node("m"), F.selected, Literal("yes")))
    reject("Explicit reviewed selection required", proposal, evidence)
    reject("requires a selection reason", proposal_graph(evidence, selected=False), evidence)


def test_validate_rejects_unsupported_orientation_and_estimand():
    evidence = evidence_graph()
    reject("Unsupported orientation", proposal_graph(evidence, orientation="sideways"), evidence)
    reject("Unsupported estimand", proposal_graph(evidence, estimand="magic"), evidence)


def test_validate_model_estimands_need_context_and_ratio_units_need_model():
    evidence = evidence_graph()
    reject("Model estimand requires reviewed context", proposal_graph(evidence, estimand="conditional-effect"), evidence)
    ratio = evidence_graph(unit="relative odds ratio")
    reject("Ratio of odds ratios requires an explicit model estimand", proposal_graph(ratio), ratio)
    ok = proposal_graph(ratio, selected=False)
    ok.add((node("m"), A.selectionReason, Literal("kept as alternate")))
    assert len(validate(ok, ratio)) == 1


@pytest.mark.parametrize("estimand", ["interaction", "association"])
def test_validate_selected_interaction_or_association_is_rejected(estimand):
    evidence = evidence_graph()
    proposal = proposal_graph(evidence, estimand=estimand, model_context="Reviewed")
    reject("retained as an alternate", proposal, evidence)


def test_validate_selected_association_comparison_is_rejected():
    evidence = evidence_graph(comparison={"kind": "association"})
    reject("retained as an alternate", proposal_graph(evidence), evidence)


def test_validate_rejects_unknown_intervention_concepts():
    evidence = evidence_graph()
    tax = taxonomy_graph()
    tax.remove((URIRef(IV_B), RDF.type, None))
    reject("Unknown intervention concept", proposal_graph(evidence), evidence, tax)


def test_validate_requires_usable_complete_two_group_rows():
    evidence = evidence_graph(value="<0.1")
    reject("Usable comparison with complete groups required", proposal_graph(evidence), evidence)
    evidence = evidence_graph()
    proposal = proposal_graph(evidence)
    proposal.set((node("g1"), F.assigned_components_complete, Literal(False)))
    reject("Usable comparison with complete groups required", proposal, evidence)


# --- merge ----------------------------------------------------------------------------

def test_merge_adds_new_and_identical_definitions():
    current = Graph()
    current.add((node("a"), node("p"), Literal("1")))
    proposal = Graph()
    proposal.add((node("a"), node("p"), Literal("1")))
    proposal.add((node("b"), node("p"), Literal("2")))
    merged = rs.merge(current, proposal)
    assert set(merged) == set(current) | set(proposal)


def test_merge_rejects_conflicting_definition():
    current = Graph()
    current.add((node("a"), node("p"), Literal("1")))
    proposal = Graph()
    proposal.add((node("a"), node("p"), Literal("2")))
    with pytest.raises(ValueError, match="Conflicting semantic definition"):
        rs.merge(current, proposal)
    proposal.add((node("a"), node("p"), Literal("1")))
    with pytest.raises(ValueError, match="Conflicting semantic definition"):
        rs.merge(current, proposal)


# --- indexed / annotate ---------------------------------------------------------------

def aggregation_graph(**override):
    g = Graph()
    values = {("stuntingPreview", "poolingEnabled"): "false", ("stuntingPreview", "confidence"): "not-assessed",
              ("stuntingPreview", "countUnit"): "distinct-study",
              ("reportedStandardError", "operation"): "retain-per-estimate",
              ("reportedStandardError", "significance"): "not-inferred-from-SE-alone"}
    for (subject, key), value in values.items():
        g.add((getattr(A, subject), getattr(A, key), Literal(override.get(key, value))))
    return g


@pytest.fixture(autouse=True)
def fresh_cache():
    rs._load.cache_clear()
    yield
    rs._load.cache_clear()


def write_config(tmp_path, proposals, evidence=None, aggregation=None):
    paths = []
    for i, proposal in enumerate(proposals):
        path = tmp_path / f"semantics{i}.ttl"
        proposal.serialize(destination=path, format="turtle")
        paths.append(str(path))
    for name, graph in (("registry", registry_graph()), ("interp", interpretation_graph()),
                        ("aggregation", aggregation or aggregation_graph())):
        graph.serialize(destination=tmp_path / (name + ".ttl"), format="turtle")
    config = {"report_semantics": paths, "source_registry": str(tmp_path / "registry.ttl"),
              "result_interpretation": str(tmp_path / "interp.ttl"),
              "aggregation_rules": str(tmp_path / "aggregation.ttl")}
    if evidence is not None:
        (tmp_path / "evidence.ttl").write_text(evidence.serialize(format="turtle"))
        config["evidence"] = str(tmp_path / "evidence.ttl")
    return config


def visible_rows(study=STUDY):
    return [{"study": study, "measurement": str(node("result1"))}]


def test_indexed_groups_closures_by_study_and_caches(tmp_path):
    config = write_config(tmp_path, [proposal_graph()])
    graph, index = rs.indexed(config["report_semantics"])
    assert list(index) == [STUDY]
    assert (node("m"), RDF.type, R.ResultMapping) in graph
    assert (node("m"), RDF.type, R.ResultMapping) in index[STUDY]
    assert (node("sm"), F.source_kind, Literal("local-rdf")) in index[STUDY]
    assert rs.indexed(config["report_semantics"])[0] is graph
    path = tmp_path / "semantics0.ttl"
    path.write_text(path.read_text() + "\n# changed\n")
    assert rs.indexed(config["report_semantics"])[0] is not graph


def test_annotate_without_report_semantics_is_noop():
    rows = visible_rows()
    assert rs.annotate(rows, Graph(), {}, Graph()) == []
    assert rows == visible_rows()


def annotate(tmp_path, proposal=None, local=None, rows=None, **config_kw):
    config = write_config(tmp_path, [proposal or proposal_graph()], **config_kw)
    rows = visible_rows() if rows is None else rows
    failures = rs.annotate(rows, local if local is not None else evidence_graph(), config, Graph())
    return rows, failures


def test_annotate_attaches_value_free_metadata(tmp_path):
    rows, failures = annotate(tmp_path)
    assert failures == []
    assert rows[0]["summary_mapping"] == {
        "selected": True, "effect_multiplier": 1, "estimand": "pairwise", "model_context": "", "study": STUDY,
        "measurement": str(node("result1")), "selector": None, "indicator": IND, "unit": "z-score",
        "tested": [IV_A], "comparator": [IV_B], "background": [], "pValueSelector": None,
        "contrast_id": str(node("cmp")), "package": False,
        "group_labels": [str(node("g1")), str(node("g2"))]}


def test_annotate_reverse_orientation_swaps_sides(tmp_path):
    evidence = evidence_graph()
    rows, failures = annotate(tmp_path, proposal_graph(evidence, orientation="reverse", estimand="marginal-effect",
                                                       model_context="Marginal"), evidence)
    mapping = rows[0]["summary_mapping"]
    assert failures == []
    assert (mapping["effect_multiplier"], mapping["tested"], mapping["comparator"]) == (-1, [IV_B], [IV_A])
    assert mapping["group_labels"] == [str(node("g2")), str(node("g1"))]
    assert (mapping["estimand"], mapping["model_context"]) == ("marginal-effect", "Marginal")


def test_annotate_infers_reverse_when_left_has_no_unique_component(tmp_path):
    evidence = evidence_graph()
    rows, _ = annotate(tmp_path, proposal_graph(evidence, left=(), right=(IV_B,)), evidence)
    mapping = rows[0]["summary_mapping"]
    assert (mapping["effect_multiplier"], mapping["tested"], mapping["comparator"], mapping["package"]) == (
        -1, [IV_B], [], False)


def test_annotate_unselected_mapping_is_marked_unselected(tmp_path):
    evidence = evidence_graph()
    proposal = proposal_graph(evidence, selected=False)
    proposal.add((node("m"), A.selectionReason, Literal("alternate")))
    rows, _ = annotate(tmp_path, proposal, evidence)
    assert rows[0]["summary_mapping"]["selected"] is False


def test_annotate_skips_other_studies_unusable_and_incomplete_findings(tmp_path):
    rows, failures = annotate(tmp_path, rows=visible_rows(OTHER_STUDY))
    assert (failures, "summary_mapping" in rows[0]) == ([], False)
    evidence = evidence_graph(value="<0.1")
    rows, failures = annotate(tmp_path, proposal_graph(evidence), evidence)
    assert (failures, "summary_mapping" in rows[0]) == ([], False)
    incomplete = proposal_graph()
    incomplete.set((node("g1"), F.assigned_components_complete, Literal(False)))
    rows, failures = annotate(tmp_path, incomplete)
    assert (failures, "summary_mapping" in rows[0]) == ([], False)


def test_annotate_leaves_rows_without_matching_measurement(tmp_path):
    rows, failures = annotate(tmp_path, rows=[{"study": STUDY, "measurement": "https://example.invalid/other"}])
    assert (failures, rows[0]) == ([], {"study": STUDY, "measurement": "https://example.invalid/other"})


def test_annotate_reports_changed_local_context_as_failure(tmp_path):
    changed = evidence_graph(unit="cm")
    rows, failures = annotate(tmp_path, proposal_graph(), changed)
    assert failures == [{"study": STUDY, "stage": "report_semantics",
                         "reason": "Local result semantics changed; mapping requires review"}]
    assert "summary_mapping" not in rows[0]


def test_annotate_prefers_configured_evidence_file(tmp_path):
    rows, failures = annotate(tmp_path, local=Graph(), evidence=evidence_graph())
    assert failures == []
    assert rows[0]["summary_mapping"]["tested"] == [IV_A]


@pytest.mark.parametrize("key", ["poolingEnabled", "confidence", "countUnit", "operation", "significance"])
def test_annotate_rejects_changed_aggregation_policy(tmp_path, key):
    with pytest.raises(ValueError, match="Unsupported maintained aggregation policy"):
        annotate(tmp_path, aggregation=aggregation_graph(**{key: "changed"}))


# --- registry_identity ----------------------------------------------------------------

def records_graph(entries):
    g = Graph()
    for study, records in entries.items():
        g.add((URIRef(study), U.records, Literal(json.dumps(records))))
    return g


PROOF = {"basis": "registry page", "source_url": "https://example.invalid/proof", "checked_by": "reviewer"}


def test_registry_identity_returns_verified_study():
    g = records_graph({STUDY: [{"source": "ctgov", "record_id": "NCT99999991", "verification": PROOF}]})
    assert rs.registry_identity(g, "ctgov", "NCT99999991") == STUDY


@pytest.mark.parametrize("proof", [None, {}, {**PROOF, "basis": ""}, {**PROOF, "source_url": None},
                                   {**PROOF, "checked_by": ""}])
def test_registry_identity_ignores_unverified_links(proof):
    record = {"source": "ctgov", "record_id": "NCT99999991"}
    if proof is not None:
        record["verification"] = proof
    g = records_graph({STUDY: [record]})
    assert rs.registry_identity(g, "ctgov", "NCT99999991") == "https://universalevidence.com/studies/ctgov/NCT99999991"


def test_registry_identity_other_record_falls_back_to_derived_uri():
    g = records_graph({STUDY: [{"source": "ctgov", "record_id": "NCT99999991", "verification": PROOF}]})
    assert rs.registry_identity(g, "ctgov", "NCT99999992") == "https://universalevidence.com/studies/ctgov/NCT99999992"
    assert rs.registry_identity(g, "isrctn", "NCT99999991") == "https://universalevidence.com/studies/isrctn/NCT99999991"


def test_registry_identity_rejects_ambiguous_links():
    record = [{"source": "ctgov", "record_id": "NCT99999991", "verification": PROOF}]
    g = records_graph({STUDY: record, OTHER_STUDY: record})
    with pytest.raises(ValueError, match="Ambiguous verified registry identity"):
        rs.registry_identity(g, "ctgov", "NCT99999991")


# --- discovery_candidates -------------------------------------------------------------

PARENT_STATE = "https://example.invalid/state/ChildGrowth"
PARENT_IV = "https://example.invalid/iv/Nutrition"


def discovery_taxonomy():
    g = Graph()
    g.add((URIRef(STATE), SKOS.broader, URIRef(PARENT_STATE)))
    g.add((URIRef(IND), U.measures, URIRef(STATE)))
    return g


def discovery_interventions():
    g = Graph()
    g.add((URIRef(IV_A), SKOS.broader, URIRef(PARENT_IV)))
    return g


def discovery_config(tmp_path, proposal=None, evidence_records=None):
    evidence = records_graph({STUDY: evidence_records if evidence_records is not None else [
        {"source": "ctgov", "record_id": "NCT99999991", "url": "https://example.invalid/r1", "verification": PROOF},
        {"source": "isrctn", "record_id": "ISRCTN99999991", "url": "https://example.invalid/r2"},
        {"source": "custom", "record_id": "X1", "url": None, "verification": PROOF}]})
    return write_config(tmp_path, [proposal or proposal_graph()], evidence=evidence)


def discover(config, state=PARENT_STATE, intervention=PARENT_IV):
    return rs.discovery_candidates(config, state, intervention, discovery_taxonomy(), discovery_interventions())


def test_discovery_returns_verified_registry_records(tmp_path):
    assert discover(discovery_config(tmp_path)) == [
        {"source": "CT.gov", "study_id": "NCT99999991", "url": "https://example.invalid/r1", "status": None,
         "discovery": "reviewed-result-attribution"},
        {"source": "custom", "study_id": "X1", "url": None, "status": None,
         "discovery": "reviewed-result-attribution"}]


def test_discovery_requires_selected_matching_state_and_intervention(tmp_path):
    config = discovery_config(tmp_path)
    assert discover(config, intervention="https://example.invalid/iv/Unrelated") == []
    assert discover(config, state="https://example.invalid/state/Other") == []


def test_discovery_skips_unselected_mappings(tmp_path):
    evidence = evidence_graph()
    proposal = proposal_graph(evidence, selected=False)
    proposal.add((node("m"), A.selectionReason, Literal("alternate")))
    assert discover(discovery_config(tmp_path, proposal)) == []


def test_discovery_uses_indicator_state_link_when_mapping_state_differs(tmp_path):
    proposal = proposal_graph()
    other = "https://example.invalid/state/Other"
    proposal.set((node("m"), F.state, URIRef(other)))
    config = discovery_config(tmp_path, proposal)
    assert len(discover(config)) == 2
    taxonomy = discovery_taxonomy()
    taxonomy.remove((URIRef(IND), U.measures, None))
    assert rs.discovery_candidates(config, PARENT_STATE, PARENT_IV, taxonomy, discovery_interventions()) == []


def test_discovery_reverse_orientation_changes_the_tested_side(tmp_path):
    evidence = evidence_graph()
    proposal = proposal_graph(evidence, orientation="reverse")
    config = discovery_config(tmp_path, proposal)
    assert discover(config) == []
    assert len(discover(config, intervention=IV_B)) == 2


def test_discovery_with_no_verified_records_or_unknown_study(tmp_path):
    assert discover(discovery_config(tmp_path, evidence_records=[{"source": "ctgov", "record_id": "N"}])) == []
    assert discover(discovery_config(tmp_path, evidence_records=[])) == []
