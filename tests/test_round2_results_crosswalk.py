import hashlib
import importlib
import json

import pytest
from rdflib import RDF, Graph, Literal, URIRef
from rdflib.collection import Collection

importlib.import_module("scripts.query_v2")
xw = importlib.import_module("result_crosswalk")
ctgov = importlib.import_module("ctgov_results")

F, R, U, P, D = xw.F, xw.R, xw.U, xw.P, xw.D
BASE = "https://example.invalid/x/"
NCT = "NCT99999991"
STUDY = "https://universalevidence.com/studies/ctgov/" + NCT
STATE = "https://example.invalid/state/Stunting"
IND = "https://example.invalid/ind/HAZ"
SUBJECT = "https://example.invalid/subject/Child"
PREFIX_OUTCOME = "/resultsSection/outcomeMeasures/0"


def node(name):
    return URIRef(BASE + name)


def put(g, n, **fields):
    for key, value in fields.items():
        g.add((n, F[key], value if isinstance(value, (URIRef, Literal)) else Literal(value)))


def add_groups(g, sm, comp1=("a",), comp2=("b",), complete=True, **extra):
    for name, comps in (("g1", comp1), ("g2", comp2)):
        n = node(name)
        g.add((n, RDF.type, P.InterventionGroup))
        put(g, n, study_mapping=sm, assigned_components_complete=Literal(complete))
        for c in comps:
            g.add((n, P.intervention, node("comp/" + c)))
        put(g, n, **extra)
    cmp_ = node("cmp")
    g.add((cmp_, P.interventionGroup, node("g1")))
    g.add((cmp_, P.comparatorGroup, node("g2")))
    return cmp_


INTERP = {"quantity": "haz difference", "semantics": "explicit", "kind": "source_comparison",
          "statistic": "difference", "orientation": "forward", "scale": "identity"}


# --- local-rdf fixture ------------------------------------------------------------

def local_graph(uncertainty=None, indicator=IND, state=STATE):
    lg = Graph()
    src = node("result1")
    values = {U.measurementStudy: URIRef(STUDY), U.ofState: URIRef(state), U.ofIndicator: URIRef(indicator),
              U.measure: Literal("HAZ"), U.unit: Literal("z-score"), U.value: Literal("0.2"),
              U.comparison: Literal('{"kind":"between-groups"}'), U.timing: Literal('{"months":6}'),
              U.subgroup: Literal("all"), U.measurementStatus: Literal("active"),
              U.outcomeStatus: Literal("reported"), U.sourceLocator: node("loc"),
              xw.Namespace("http://www.w3.org/ns/prov#").wasDerivedFrom: node("doc")}
    for pred, value in values.items():
        lg.add((src, pred, value))
    if uncertainty is not None:
        lg.add((src, U.uncertainty, Literal(uncertainty)))
    lg.add((node("loc"), D.description, Literal("page 3")))
    lg.add((node("doc"), D.title, Literal("Report")))
    return lg


def local_crosswalk(lg, stale=False, kind="local-rdf", comparison=True, **mapping_extra):
    g = Graph()
    sm, m, ex, interp = node("sm"), node("m"), node("ex"), node("interp")
    g.add((m, RDF.type, R.ResultMapping))
    context = xw.local_context(lg, [node("result1")])
    put(g, sm, source_kind=kind, study=URIRef(STUDY), subject=URIRef(SUBJECT), source="https://example.invalid/report",
        context_sha256="stale" if stale else ctgov.digest(context))
    put(g, ex, kind="local", source=xw.Namespace("http://www.w3.org/ns/prov#").wasDerivedFrom)
    for key, pred in (("value", U.value), ("unit", U.unit), ("timing", U.timing), ("uncertainty", U.uncertainty),
                      ("subgroup", U.subgroup), ("comparison", U.comparison), ("measure", U.measure)):
        put(g, ex, **{key: pred})
    put(g, interp, **INTERP)
    put(g, m, study_mapping=sm, extractor=ex, interpretation=interp, indicator=URIRef(IND),
        state=URIRef(STATE), source_result=node("result1"), **mapping_extra)
    cmp_ = add_groups(g, sm, complete=True)
    if comparison:
        g.add((m, F.comparison, cmp_))
    return g


def se_policy(g, **override):
    policy = R["interpretations/reportedStandardError"]
    fields = {"kind": "standard-error", "operation": "preserve-reported", "domain": "finite-nonnegative",
              "interval_policy": "no-automatic-conversion", "confidence_policy": "not-assessed", **override}
    put(g, policy, **fields)


def run_local(uncertainty=None, **kw):
    lg = local_graph(uncertainty)
    return xw.execute(local_crosswalk(lg, **kw), {}, lg)


# --- local_context ----------------------------------------------------------------

def test_local_context_is_sorted_and_limited_to_listed_predicates():
    lg = local_graph()
    lg.add((node("result1"), U.value, Literal("ignored by context")))
    triples = xw.local_context(lg, [node("result1")])
    assert triples == sorted(triples)
    assert len(triples) == 11
    assert (str(node("result1")), str(U.unit), "z-score") in triples
    assert all(t[1] != str(U.value) for t in triples)
    assert xw.local_context(lg, [node("absent")]) == []


# --- pointer ----------------------------------------------------------------------

def test_pointer_walks_dicts_lists_and_escapes():
    doc = {"a": [{"b/c": {"d~e": 7}}]}
    assert xw.pointer(doc, "") is doc
    assert xw.pointer(doc, "/a/0/b~1c/d~0e") == 7
    assert xw.pointer(doc, "/a/5") is None
    assert xw.pointer(doc, "/a/x") is None
    assert xw.pointer(doc, "/missing") is None
    assert xw.pointer(doc, "/a/0/b~1c/d~0e/deeper") is None


# --- load_crosswalk ---------------------------------------------------------------

def layer_setup(tmp_path, **override):
    root = tmp_path / "repo"
    cross = root / "vocabularies" / "crosswalks"
    cross.mkdir(parents=True)
    layers = {"source_registry": root / "vocabularies" / "sources.ttl",
              "semantic_crosswalk": cross / "semantic.ttl", "result_interpretation": cross / "interp.ttl"}
    body = "@prefix ex: <https://example.invalid/> .\nex:{0} ex:p ex:o .\n"
    manifest = ["@prefix f: <" + str(F) + "> .", "@prefix r: <" + str(R) + "> .",
                "<https://example.invalid/manifest> a r:Crosswalk ;"]
    for key, path in layers.items():
        text = body.format(key)
        path.write_text(text)
        digest = override.get(key + "_sha", hashlib.sha256(text.encode()).hexdigest())
        link = override.get(key + "_uri", path.as_uri())
        manifest.append(f'  f:{key} <{link}> ; f:{key}_sha256 "{digest}" ;')
    manifest.append("  .")
    entry = cross / "manifest.ttl"
    entry.write_text("\n".join(manifest))
    return entry, layers


def test_load_crosswalk_returns_plain_graph_without_layer_links(tmp_path):
    path = tmp_path / "plain.ttl"
    path.write_text("@prefix ex: <https://example.invalid/> . ex:a ex:b ex:c .\n")
    g = xw.load_crosswalk(path)
    assert sorted(str(t[2]) for t in g) == ["https://example.invalid/c"]


def test_load_crosswalk_merges_checked_layers(tmp_path):
    entry, _ = layer_setup(tmp_path)
    g = xw.load_crosswalk(entry)
    subjects = {str(s) for s in g.subjects() if str(s).startswith("https://example.invalid/") and "manifest" not in str(s)}
    assert subjects == {"https://example.invalid/source_registry", "https://example.invalid/semantic_crosswalk",
                        "https://example.invalid/result_interpretation"}


def test_load_crosswalk_checksum_mismatch(tmp_path):
    entry, _ = layer_setup(tmp_path, semantic_crosswalk_sha="0" * 64)
    with pytest.raises(ValueError, match="checksum mismatch"):
        xw.load_crosswalk(entry)


def test_load_crosswalk_rejects_remote_layer(tmp_path):
    entry, _ = layer_setup(tmp_path, semantic_crosswalk_uri="https://example.invalid/layer.ttl")
    with pytest.raises(ValueError, match="must be local files"):
        xw.load_crosswalk(entry)


def test_load_crosswalk_rejects_layer_outside_manifest_directory(tmp_path):
    entry, layers = layer_setup(tmp_path)
    other = entry.parent.parent / "other.ttl"
    other.write_text("@prefix ex: <https://example.invalid/> . ex:q ex:p ex:o .\n")
    entry.write_text(entry.read_text().replace(layers["result_interpretation"].as_uri(), other.as_uri()))
    with pytest.raises(ValueError, match="outside manifest directory"):
        xw.load_crosswalk(entry)


def test_load_crosswalk_rejects_unexpected_shared_registry(tmp_path):
    entry, layers = layer_setup(tmp_path)
    entry.write_text(entry.read_text().replace("sources.ttl", "crosswalks/semantic.ttl"))
    with pytest.raises(ValueError, match="Unexpected shared source registry"):
        xw.load_crosswalk(entry)


def test_load_crosswalk_requires_single_root_and_complete_layers(tmp_path):
    entry, _ = layer_setup(tmp_path)
    text = entry.read_text()
    entry.write_text(text.replace("a r:Crosswalk ;", "a r:Other ;"))
    with pytest.raises(ValueError, match="Expected one crosswalk manifest"):
        xw.load_crosswalk(entry)
    entry.write_text(text.replace('f:semantic_crosswalk_sha256 "', 'f:ignored "'))
    with pytest.raises(ValueError, match="Missing or ambiguous crosswalk layer"):
        xw.load_crosswalk(entry)


def test_load_crosswalk_four_layer_profile_checks_aggregation_rules(tmp_path):
    entry, layers = layer_setup(tmp_path)
    agg = entry.parent / "agg.ttl"
    agg.write_text("@prefix ex: <https://example.invalid/> . ex:aggregation ex:p ex:o .\n")
    extra = f'<https://example.invalid/manifest> <{F.aggregation_rules}> <{agg.as_uri()}> .\n'
    good = hashlib.sha256(agg.read_bytes()).hexdigest()
    entry.write_text(entry.read_text() + extra)
    with pytest.raises(ValueError, match="Missing or ambiguous crosswalk layer"):
        xw.load_crosswalk(entry)
    entry.write_text(entry.read_text() + f'<https://example.invalid/manifest> <{F.aggregation_rules_sha256}> "{good}" .\n')
    g = xw.load_crosswalk(entry)
    assert (URIRef("https://example.invalid/aggregation"), None, None) in g


# --- execute: local-rdf -----------------------------------------------------------

def test_execute_local_resolves_full_record():
    (record,) = run_local()
    assert record == {
        "mapping": str(node("m")), "study": STUDY, "subject": SUBJECT, "indicator": IND, "state": STATE,
        "kind": "source_comparison", "source": "https://example.invalid/report", "confidence": "not assessed",
        "source_result": str(node("result1")), "value": "0.2", "unit": "z-score", "timing": {"months": 6},
        "uncertainty": None, "subgroup": "all", "comparison": {"kind": "between-groups"}, "measure": "HAZ",
        "provenance": [str(node("doc"))],
        "numerical_validation": {
            "estimate": {"status": "valid", "reason": None},
            "confidence_interval": {"status": "missing", "reason": "No explicitly identified interval supplied"},
            "dispersion": {"status": "unsupported", "reason": "No supported SD/SE type supplied"},
            "p_value": {"status": "missing", "reason": "Not supplied"}},
        "numerically_usable": True, "direction": "increase", "comparison_id": str(node("cmp")),
        "groups": [{"id": str(node("g1")), "components": [str(node("comp/a"))], "complete": True},
                   {"id": str(node("g2")), "components": [str(node("comp/b"))], "complete": True}],
        "shared_components": [], "left_only": [str(node("comp/a"))], "right_only": [str(node("comp/b"))]}


def test_execute_local_missing_optional_values_become_none():
    lg = local_graph()
    lg.remove((node("result1"), U.subgroup, None))
    (record,) = xw.execute(local_crosswalk(lg), {}, lg)
    assert record["subgroup"] is None


def test_execute_local_non_json_timing_falls_back_to_text():
    lg = local_graph()
    lg.set((node("result1"), U.timing, Literal("six months")))
    cw = local_crosswalk(lg)
    (record,) = xw.execute(cw, {}, lg)
    assert record["timing"] == "six months"


def test_execute_local_standard_error_valid_and_invalid():
    lg = local_graph('{"kind":"standard-error","value":"0.05"}')
    cw = local_crosswalk(lg)
    se_policy(cw)
    (ok,) = xw.execute(cw, {}, lg)
    assert ok["uncertainty_assessment"] == "Reported standard error; interval and significance not inferred"
    # Pinned oddity: a valid standard error still carries the rule text as its reason.
    assert ok["numerical_validation"]["dispersion"] == {
        "status": "valid", "reason": "Reported standard error must be finite and nonnegative"}
    assert ok["numerically_usable"] is True
    lg2 = local_graph('{"kind":"standard-error","value":"-0.05"}')
    cw2 = local_crosswalk(lg2)
    se_policy(cw2)
    (bad,) = xw.execute(cw2, {}, lg2)
    assert bad["numerical_validation"]["dispersion"] == {
        "status": "invalid", "reason": "Reported standard error must be finite and nonnegative"}
    assert (bad["numerically_usable"], bad["direction"]) == (False, "unknown/unsupported")


def test_execute_local_standard_error_requires_exact_policy():
    lg = local_graph('{"kind":"standard-error","value":"0.05"}')
    cw = local_crosswalk(lg)
    with pytest.raises(ValueError, match="Unsupported standard-error interpretation policy"):
        xw.execute(cw, {}, lg)
    se_policy(cw, operation="convert")
    with pytest.raises(ValueError, match="Unsupported standard-error interpretation policy"):
        xw.execute(cw, {}, lg)


def test_execute_local_confidence_interval_is_validated():
    lg = local_graph('{"kind":"confidence-interval","lower":"0.3","upper":"0.1","level":"95"}')
    (record,) = xw.execute(local_crosswalk(lg), {}, lg)
    assert record["numerical_validation"]["confidence_interval"]["status"] == "invalid"
    assert record["numerical_validation"]["confidence_interval"]["reason"] == "Confidence lower bound exceeds upper bound"
    assert record["numerically_usable"] is False


@pytest.mark.parametrize("raw,message", [
    ('{"kind":"bootstrap"}', "Unsupported local uncertainty kind"),
    ('[1]', "Malformed local uncertainty")])
def test_execute_local_rejects_unsupported_uncertainty(raw, message):
    lg = local_graph(raw)
    with pytest.raises(ValueError, match=message):
        xw.execute(local_crosswalk(lg), {}, lg)


def test_execute_local_detects_changed_context_and_mismatches():
    lg = local_graph()
    with pytest.raises(ValueError, match="Local result semantics changed"):
        xw.execute(local_crosswalk(lg, stale=True), {}, lg)
    cw = local_crosswalk(lg)
    cw.set((node("m"), F.indicator, URIRef("https://example.invalid/ind/Other")))
    with pytest.raises(ValueError, match="Local indicator/State mismatch"):
        xw.execute(cw, {}, lg)
    cw2 = local_crosswalk(lg, kind="spreadsheet")
    with pytest.raises(ValueError, match="Unsupported source kind"):
        xw.execute(cw2, {}, lg)


def test_execute_unusable_estimate_has_unknown_direction():
    lg = local_graph()
    lg.set((node("result1"), U.value, Literal("<0.1")))
    (record,) = xw.execute(local_crosswalk(lg), {}, lg)
    assert record["value"] == "<0.1"
    assert record["numerical_validation"]["estimate"] == {
        "status": "nonscalar", "reason": "Threshold or nonnumeric source value"}
    assert (record["numerically_usable"], record["direction"]) == (False, "unknown/unsupported")


def test_execute_without_mappings_returns_empty():
    assert xw.execute(Graph(), {}, Graph()) == []


# --- execute: template/field/one --------------------------------------------------

def move_to_template(cw, owner, key, template):
    for o in list(cw.objects(owner, F[key])):
        cw.remove((owner, F[key], o))
        cw.add((template, F[key], o))


def test_one_resolves_through_templates_and_rejects_ambiguous_templates():
    lg = local_graph()
    cw = local_crosswalk(lg)
    template = node("template")
    move_to_template(cw, node("ex"), "value", template)
    put(cw, node("ex"), template=template)
    (record,) = xw.execute(cw, {}, lg)
    assert record["value"] == "0.2"
    put(cw, node("ex"), template=node("other-template"))
    with pytest.raises(ValueError, match="Ambiguous mapping template"):
        xw.execute(cw, {}, lg)


def test_rule_fields_do_not_follow_templates():
    # Pinned oddity: interpretation fields are read directly, so a template adds nothing.
    lg = local_graph()
    cw = local_crosswalk(lg)
    for key in INTERP:
        move_to_template(cw, node("interp"), key, node("template"))
    put(cw, node("interp"), template=node("template"))
    (record,) = xw.execute(cw, {}, lg)
    assert record["direction"] == "unknown/unsupported"


def test_one_rejects_cyclic_templates_and_missing_or_duplicate_fields():
    lg = local_graph()
    cw = local_crosswalk(lg)
    cw.remove((node("ex"), F.value, None))
    put(cw, node("ex"), template=node("t1"))
    put(cw, node("t1"), template=node("t2"))
    put(cw, node("t2"), template=node("t1"))
    with pytest.raises(ValueError, match="Cyclic mapping template"):
        xw.execute(cw, {}, lg)
    cw = local_crosswalk(lg)
    cw.add((node("m"), F.indicator, URIRef("https://example.invalid/ind/second")))
    with pytest.raises(ValueError, match="Ambiguous/missing indicator"):
        xw.execute(cw, {}, lg)
    cw = local_crosswalk(lg)
    cw.remove((node("m"), F.state, None))
    with pytest.raises(ValueError, match="Ambiguous/missing state"):
        xw.execute(cw, {}, lg)


# --- execute: groups --------------------------------------------------------------

def test_groups_from_single_group_and_sequence():
    lg = local_graph()
    cw = local_crosswalk(lg, comparison=False)
    put(cw, node("m"), group=node("g1"))
    (record,) = xw.execute(cw, {}, lg)
    assert [g["id"] for g in record["groups"]] == [str(node("g1"))]
    assert "shared_components" not in record and "comparison_id" not in record
    cw = local_crosswalk(lg, comparison=False)
    seq = node("seq")
    Collection(cw, seq, [node("g2"), node("g1")])
    put(cw, node("m"), groups=seq)
    (record,) = xw.execute(cw, {}, lg)
    assert [g["id"] for g in record["groups"]] == [str(node("g2")), str(node("g1"))]
    (record,) = xw.execute(local_crosswalk(lg, comparison=False), {}, lg)
    assert record["groups"] == []


def test_comparison_requires_distinct_defined_groups():
    lg = local_graph()
    cw = local_crosswalk(lg)
    cw.set((node("cmp"), P.comparatorGroup, node("g1")))
    with pytest.raises(ValueError, match="distinct defined groups"):
        xw.execute(cw, {}, lg)
    cw = local_crosswalk(lg)
    cw.remove((node("cmp"), P.comparatorGroup, None))
    with pytest.raises(ValueError, match="distinct defined groups"):
        xw.execute(cw, {}, lg)


def test_group_must_belong_to_the_study_mapping():
    lg = local_graph()
    cw = local_crosswalk(lg)
    cw.set((node("g2"), F.study_mapping, node("sm-other")))
    with pytest.raises(ValueError):
        xw.execute(cw, {}, lg)
    cw = local_crosswalk(lg)
    cw.remove((node("g2"), RDF.type, P.InterventionGroup))
    with pytest.raises(ValueError, match="Undefined or wrong-study group"):
        xw.execute(cw, {}, lg)


def test_incomplete_groups_skip_component_differences():
    lg = local_graph()
    cw = local_crosswalk(lg)
    cw.set((node("g1"), F.assigned_components_complete, Literal(False)))
    put(cw, node("g1"), review_note="components unknown")
    (record,) = xw.execute(cw, {}, lg)
    assert record["groups"][0] == {"id": str(node("g1")), "components": [str(node("comp/a"))],
                                   "complete": False, "review_note": "components unknown"}
    assert "left_only" not in record and "shared_components" not in record


def test_shared_components_are_split_from_differences():
    lg = local_graph()
    cw = local_crosswalk(lg)
    cw.add((node("g1"), P.intervention, node("comp/shared")))
    cw.add((node("g2"), P.intervention, node("comp/shared")))
    (record,) = xw.execute(cw, {}, lg)
    assert record["shared_components"] == [str(node("comp/shared"))]
    assert record["left_only"] == [str(node("comp/a"))]
    assert record["right_only"] == [str(node("comp/b"))]


# --- to_rdf (local provenance) -----------------------------------------------------

def test_to_rdf_local_provenance_requires_local_graph():
    lg = local_graph()
    (record,) = xw.execute(local_crosswalk(lg), {}, lg)
    with pytest.raises(ValueError, match="Local provenance graph required"):
        xw.to_rdf([record])
    out = xw.to_rdf([record], local_graph=lg)
    n = URIRef(record["mapping"] + "/resolved")
    assert set(out.objects(n, U.sourceLocator)) == {node("loc")}
    assert (node("loc"), D.description, Literal("page 3")) in out
    assert (node("doc"), D.title, Literal("Report")) in out
    assert set(out.objects(n, U.value)) == {Literal(xw.number("0.2"))}
    assert set(out.objects(n, U.unit)) == {Literal("z-score")}
    assert set(out.objects(n, U.direction)) == {Literal("increase")}


def test_execute_local_zero_standard_error_is_valid():
    lg = local_graph('{"kind":"standard-error","value":"0"}')
    cw = local_crosswalk(lg)
    se_policy(cw)
    (record,) = xw.execute(cw, {}, lg)
    assert (record["numerical_validation"]["dispersion"]["status"], record["numerically_usable"]) == ("valid", True)
