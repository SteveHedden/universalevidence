import copy
import importlib
from types import SimpleNamespace

import pytest
from rdflib import RDF, Graph, URIRef

importlib.import_module("scripts.query_v2")
api = importlib.import_module("api_result_semantics")
ctgov = importlib.import_module("ctgov_results")

UE = ctgov.UE
KEY = "ctgov-indicator:v1|example"
LOCATOR = "#/resultsSection/outcomeMeasures/0/analyses/0"
IV_A = "https://example.invalid/iv/A"
IV_B = "https://example.invalid/iv/B"
IV_SHARED = "https://example.invalid/iv/Shared"
COMPARISON = {"statistic": "difference", "scale": "identity"}


def taxonomy():
    g = Graph()
    for iv in (IV_A, IV_B, IV_SHARED):
        g.add((URIRef(iv), RDF.type, UE.Intervention))
    return g


def component(instance, concept, description="described"):
    return {"instance": instance, "concept": concept, "description": description}


def group(source_id, comps, label=None, complete=True):
    return {"source_id": source_id, "label": label or "Arm " + source_id, "components": comps, "complete": complete}


def entry():
    return {"key": KEY, "locator": LOCATOR, "rule_sha256": ctgov.digest(COMPARISON), "context_sha256": "ctx",
            "groups": [group("G1", [component("i1", IV_A), component("s", IV_SHARED)]),
                       group("G2", [component("i2", IV_B), component("s", IV_SHARED)])],
            "multiplier": 1, "selected": True, "timepoint": "6 months", "reason": "reviewed"}


def record(kind="source_comparison"):
    return {"mapping": {"key": KEY, "context_sha256": "ctx"}, "reported": True, "numerically_usable": True,
            "kind": kind, "locator": LOCATOR, "comparison": dict(COMPARISON),
            "classification": {"direction": "increase"}, "context": {"groups": [{"id": "G1"}, {"id": "G2"}]}}


def test_identity_is_key_and_locator():
    assert api.identity(entry()) == (KEY, LOCATOR)


def test_validate_returns_attribution_metadata():
    e = entry()
    out = api.validate(e, record(), taxonomy())
    assert out == {"tested": [IV_A], "comparator": [IV_B], "background": [IV_SHARED], "package": False,
                   "group_labels": ["Arm G1", "Arm G2"], "effect_multiplier": 1, "summary_timepoint": "6 months",
                   "contrast_id": ctgov.digest({"key": KEY, "locator": LOCATOR, "groups": e["groups"]})}


def test_validate_package_when_several_tested_components():
    e = entry()
    e["groups"][0]["components"].append(component("i3", IV_B))
    out = api.validate(e, record(), taxonomy())
    assert (out["tested"], out["comparator"], out["package"]) == ([IV_A, IV_B], [IV_B], True)


def test_validate_derived_comparison_checks_operand_orientation():
    r = record("derived_comparison")
    e = entry()
    assert api.validate(e, r, taxonomy())["effect_multiplier"] == 1
    e["multiplier"] = -1
    with pytest.raises(ValueError, match="Derived operand orientation mismatch"):
        api.validate(e, r, taxonomy())
    e["groups"].reverse()
    assert api.validate(e, r, taxonomy())["effect_multiplier"] == -1


def mutate_entry(fn):
    def apply(e, r):
        fn(e)
    return apply


def mutate_record(fn):
    def apply(e, r):
        fn(r)
    return apply


def change_rule(e, r, **fields):
    r["comparison"].update(fields)
    e["rule_sha256"] = ctgov.digest(r["comparison"])


CASES = [
    ("extra field", mutate_entry(lambda e: e.update(extra=1)), "Explicit exact attribution"),
    ("not selected", mutate_entry(lambda e: e.update(selected=False)), "Explicit exact attribution"),
    ("no mapping", mutate_record(lambda r: r.pop("mapping")), "No usable maintained API comparison"),
    ("not reported", mutate_record(lambda r: r.update(reported=False)), "No usable maintained API comparison"),
    ("not usable", mutate_record(lambda r: r.update(numerically_usable=False)), "No usable maintained API comparison"),
    ("descriptive", mutate_record(lambda r: r.update(kind="arm_level")), "Descriptive records"),
    ("stale key", mutate_entry(lambda e: e.update(key="other")), "Stale API attribution"),
    ("stale locator", mutate_entry(lambda e: e.update(locator="#other")), "Stale API attribution"),
    ("stale context", mutate_entry(lambda e: e.update(context_sha256="old")), "Stale API attribution"),
    ("stale rule", mutate_entry(lambda e: e.update(rule_sha256="old")), "Stale API attribution"),
    ("log statistic", lambda e, r: change_rule(e, r, statistic="log_ratio"), "identity-scale"),
    ("log scale", lambda e, r: change_rule(e, r, scale="explicit_log_ratio"), "identity-scale"),
    ("bool multiplier", mutate_entry(lambda e: e.update(multiplier=True)), "Invalid comparison orientation"),
    ("zero multiplier", mutate_entry(lambda e: e.update(multiplier=0)), "Invalid comparison orientation"),
    ("unknown direction", mutate_record(lambda r: r["classification"].update(direction="unknown/unsupported")),
     "Unsupported comparison direction"),
    ("blank timepoint", mutate_entry(lambda e: e.update(timepoint="  ")), "Missing timepoint"),
    ("non-text reason", mutate_entry(lambda e: e.update(reason=None)), "Missing reason"),
    ("one group", mutate_entry(lambda e: e["groups"].pop()), "Exactly two matching source groups"),
    ("wrong source ids", mutate_entry(lambda e: e["groups"][1].update(source_id="G9")), "Exactly two matching source groups"),
    ("incomplete group", mutate_entry(lambda e: e["groups"][0].update(complete=False)), "Complete explicit groups"),
    ("empty label", mutate_entry(lambda e: e["groups"][0].update(label="")), "Complete explicit groups"),
    ("group extra key", mutate_entry(lambda e: e["groups"][0].update(x=1)), "Complete explicit groups"),
    ("component blank description", mutate_entry(lambda e: e["groups"][0]["components"][0].update(description="")),
     "Invalid assigned component"),
    ("component extra key", mutate_entry(lambda e: e["groups"][0]["components"][0].update(x=1)),
     "Invalid assigned component"),
    ("unknown concept", mutate_entry(lambda e: e["groups"][0]["components"][0].update(concept="https://example.invalid/iv/Nope")),
     "Unknown intervention concept"),
    ("duplicate component", mutate_entry(lambda e: e["groups"][0]["components"].append(component("i1", IV_A))),
     "Duplicate group component"),
    ("disagreeing shared", mutate_entry(lambda e: e["groups"][1]["components"][1].update(description="other")),
     "Shared component definitions disagree"),
    ("no tested component", mutate_entry(lambda e: e["groups"][0].update(components=[component("s", IV_SHARED)])),
     "Tested components need reviewed taxonomy attribution"),
    ("unattributed tested", mutate_entry(lambda e: e["groups"][0]["components"][0].update(concept=None)),
     "Tested components need reviewed taxonomy attribution"),
]


@pytest.mark.parametrize("label,mutate,message", CASES, ids=[c[0] for c in CASES])
def test_validate_rejections(label, mutate, message):
    e, r = entry(), record()
    mutate(e, r)
    with pytest.raises(ValueError, match=message):
        api.validate(e, r, taxonomy())


def test_validate_group_list_type_is_checked():
    e = entry()
    e["groups"] = tuple(e["groups"])
    with pytest.raises(ValueError, match="Exactly two matching source groups"):
        api.validate(e, record(), taxonomy())


def test_validate_null_concept_allowed_on_non_tested_side():
    e = entry()
    e["groups"][1]["components"][0]["concept"] = None
    out = api.validate(e, record(), taxonomy())
    assert out["comparator"] == []


# --- indexed / annotate ---------------------------------------------------------------

@pytest.fixture
def rules(tmp_path, monkeypatch):
    path = tmp_path / "rules.ttl"
    path.write_text("# rules loaded through the faked reader\n")
    state = {"entries": [entry()]}
    monkeypatch.setattr(api, "load_rules", lambda p: {"outcomes": state["entries"]})
    api._load.cache_clear()
    yield path, state
    api._load.cache_clear()


def test_indexed_builds_identity_index(rules):
    path, _ = rules
    assert api.indexed(path) == {(KEY, LOCATOR): entry()}


def test_indexed_rejects_duplicate_identities(rules):
    path, state = rules
    state["entries"] = [entry(), entry()]
    with pytest.raises(ValueError, match="Duplicate API attribution"):
        api.indexed(path)


def test_indexed_reloads_when_file_changes(rules):
    path, state = rules
    assert len(api.indexed(path)) == 1
    state["entries"] = []
    assert len(api.indexed(path)) == 1
    path.write_text("# changed and longer\n")
    assert api.indexed(path) == {}


URL = "https://clinicaltrials.gov/api/v2/studies/NCT99999991"
SHA = "f" * 64
MID = URL + "#sha256-" + SHA + LOCATOR


def response(nct="NCT99999991"):
    return SimpleNamespace(url=URL, sha256=SHA, payload={"protocolSection": {"identificationModule": {"nctId": nct}}})


def result_row():
    return {"measurement": MID, "study": "https://universalevidence.com/studies/ctgov/NCT99999991",
            "indicator": "https://example.invalid/ind/HAZ", "unit": "z-score"}


def api_record(study="NCT99999991"):
    r = record()
    r["study"] = study
    return r


def test_annotate_attaches_value_free_mapping(rules):
    path, _ = rules
    rows = [result_row()]
    failures = api.annotate(rows, [{"responses": [response()], "records": [api_record()]}], path, taxonomy())
    assert failures == []
    mapping = rows[0]["summary_mapping"]
    assert mapping["tested"] == [IV_A] and mapping["effect_multiplier"] == 1
    assert (mapping["study"], mapping["measurement"], mapping["selector"], mapping["pValueSelector"]) == (
        rows[0]["study"], MID, None, None)
    assert (mapping["indicator"], mapping["unit"]) == (rows[0]["indicator"], "z-score")


def test_annotate_reports_validation_failures(rules):
    path, state = rules
    state["entries"][0]["selected"] = False
    rows = [result_row()]
    failures = api.annotate(rows, [{"responses": [response()], "records": [api_record()]}], path, taxonomy())
    assert failures == [{"study": "NCT99999991", "stage": "api_semantics",
                         "reason": "Explicit exact attribution contract and selection required"}]
    assert "summary_mapping" not in rows[0]


def unmatched_cases():
    other_key = api_record()
    other_key["mapping"] = {**other_key["mapping"], "key": "other"}
    no_mapping = api_record()
    del no_mapping["mapping"]
    other_locator = api_record()
    other_locator["locator"] = "#other"
    return [("different study", [api_record("NCT99999992")]), ("no mapping", [no_mapping]),
            ("unindexed key", [other_key]), ("unindexed locator", [other_locator])]


@pytest.mark.parametrize("label,records", unmatched_cases(), ids=lambda x: x if isinstance(x, str) else "")
def test_annotate_skips_unmatched_records_silently(rules, label, records):
    path, _ = rules
    rows = [result_row()]
    assert api.annotate(rows, [{"responses": [response()], "records": copy.deepcopy(records)}], path, taxonomy()) == []
    assert "summary_mapping" not in rows[0]


def test_annotate_ignores_exceptions_and_unseen_rows(rules):
    path, _ = rules
    rows = [{**result_row(), "measurement": "https://example.invalid/elsewhere"}]
    results = [RuntimeError("fetch failed"), {"responses": [response()], "records": [api_record()]}]
    assert api.annotate(rows, results, path, taxonomy()) == []
    assert "summary_mapping" not in rows[0]
