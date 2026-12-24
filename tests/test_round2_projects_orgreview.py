"""Direct tests for organization_followups review validation, rendering and verification."""
import copy
import importlib
import json

import pytest
from rdflib import Graph, Literal, URIRef

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
kit = importlib.import_module("round2_projects_kit")
ok = importlib.import_module("round2_projects_orgkit")
lifecycle, tx = ok.lifecycle, ok.tx

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
PROV = "http://www.w3.org/ns/prov#"
SCHEMA = "https://schema.org/"
DCT = "http://purl.org/dc/terms/"
SKOS = "http://www.w3.org/2004/02/skos/core#"


@pytest.fixture(autouse=True)
def calm_environment(monkeypatch):
    monkeypatch.delenv("TEACHER_ROOT", raising=False)


def setup(tmp_path, disposition="publish"):
    cfg, item = ok.world(tmp_path)
    return cfg, item, ok.review(tmp_path, disposition)


def check(tmp_path, edit, disposition="publish"):
    cfg, item, review = setup(tmp_path, disposition)
    box = {"cfg": cfg, "item": item, "review": review}
    edit(box)
    return lifecycle.validate_review(tmp_path, box["cfg"], box["item"], box["review"])


def test_target_is_the_store_plus_the_slice_hash():
    import hashlib
    assert lifecycle.target("slice-1") == "evidence/organization-followups/" + hashlib.sha256(b"slice-1").hexdigest() + ".json"


def test_evidence_accepts_sealed_quoted_captures(tmp_path):
    assert lifecycle.evidence(tmp_path, [ok.evidence(tmp_path)]) is None


@pytest.mark.parametrize("edit,message", [
    (lambda r: r.update(quote=""), "^Exact supporting quotation required$"),
    (lambda r: r.pop("quote"), "^Exact supporting quotation required$"),
    (lambda r: r.update(locator=""), "^Evidence requires capture, hash, locator and source URL$"),
    (lambda r: r.update(url="not a url"), "^Invalid absolute identity: not a url$"),
    (lambda r: r.update(sha256="0" * 64), "^Stale or changed evidence/output: evidence/e1.txt$"),
])
def test_evidence_rejects_unsupported_captures(tmp_path, edit, message):
    ref = ok.evidence(tmp_path)
    edit(ref)
    with pytest.raises(ValueError, match=message):
        lifecycle.evidence(tmp_path, [ref])


@pytest.mark.parametrize("items", [None, []])
def test_evidence_requires_at_least_one_capture(tmp_path, items):
    with pytest.raises(ValueError, match="^Located source evidence required$"):
        lifecycle.evidence(tmp_path, items)


def test_vocabulary_lists_only_concepts_in_the_scheme(tmp_path):
    ok.world(tmp_path)
    path = "vocabularies/agent-classification.ttl"
    assert lifecycle.vocabulary(tmp_path, path, ok.TYPE) == {ok.TYPE + "Ngo"}
    assert lifecycle.vocabulary(tmp_path, path, ok.ROLE) == {ok.ROLE + "Implementer", ok.ROLE + "Funder"}
    assert lifecycle.vocabulary(tmp_path, path, "https://example.invalid/none") == set()


def test_validate_review_accepts_full_publication_and_returns_it(tmp_path):
    cfg, item, review = setup(tmp_path)
    before = copy.deepcopy(review)
    assert lifecycle.validate_review(tmp_path, cfg, item, review) is review
    assert review == before


@pytest.mark.parametrize("disposition", ["no-change", "insufficient-evidence", "out-of-scope"])
def test_validate_review_accepts_nonpublication_dispositions(tmp_path, disposition):
    cfg, item, review = setup(tmp_path, disposition)
    assert lifecycle.validate_review(tmp_path, cfg, item, review)["disposition"] == disposition


def test_validate_review_accepts_organizations_without_a_project(tmp_path):
    result = check(tmp_path, lambda b: b["review"].update(project=None))
    assert result["project"] is None and len(result["organizations"]) == 1


HEADER = [
    (lambda b: b["item"]["findings"][0].update(check="other"), "Exact follow-up assignment required"),
    (lambda b: b["review"].update(slice_id="slice-2"), "Exact follow-up assignment required"),
    (lambda b: b["review"].update(source="ctgov"), "Review source identity differs from assignment"),
    (lambda b: b["review"].update(study_id="XM-EXAMPLE-0002"), "Review source identity differs from assignment"),
    (lambda b: b["review"].update(version=2), "Version, review author and substantive rationale required"),
    (lambda b: b["review"].update(reviewer=""), "Version, review author and substantive rationale required"),
    (lambda b: b["review"].pop("reason"), "Version, review author and substantive rationale required"),
    (lambda b: b["review"].pop("reviewed_at"), "Review date required"),
    (lambda b: b["review"].update(reviewed_at="2026-01-01T00:00:00"), "Review timestamp requires timezone"),
    (lambda b: b["review"].update(evidence=[]), "Located source evidence required"),
    (lambda b: b["review"]["evidence"][0].update(quote=""), "Exact supporting quotation required"),
    (lambda b: b["review"].update(disposition="maybe"), "Explicit final research disposition required"),
    (lambda b: b["review"].update(disposition="no-change"), "Nonpublication disposition cannot add facts"),
    (lambda b: b["review"].update(organizations=[], project=None), "Publication needs structured supported facts"),
    (lambda b: b["review"].update(identity_transaction="f" * 64), "Refresh review against the active organization identity snapshot"),
    (lambda b: b["cfg"]["dependencies"].append({"path": "config/adapter.py", "sha256": "0" * 64}),
     "Stale or changed evidence/output: config/adapter.py"),
]


@pytest.mark.parametrize("edit,message", HEADER)
def test_validate_review_header_errors(tmp_path, edit, message):
    with pytest.raises(ValueError, match="^" + message + "$"):
        check(tmp_path, edit)


def test_validate_review_requires_study_in_admitted_cohort(tmp_path):
    def move(box):
        box["item"]["findings"][0]["study_work"]["study_id"] = "XM-EXAMPLE-0002"
        box["review"]["study_id"] = "XM-EXAMPLE-0002"
    with pytest.raises(ValueError, match="^Source is not in the explicitly admitted follow-up cohort$"):
        check(tmp_path, move)


ORGANIZATIONS = [
    (lambda o: o.update(id="not a url"), "Invalid absolute identity: not a url"),
    (lambda o: o.update(id="https://example.invalid/agents/x"), "Unique UE organization identity and name required"),
    (lambda o: o.update(name=""), "Unique UE organization identity and name required"),
    (lambda o: o.update(identity_evidence=[]), "Located source evidence required"),
    (lambda o: o.pop("identity_rationale"), "Explicit legal/entity identity rationale required"),
    (lambda o: o.pop("identifier_reconciliation"), "New identities require explicit reconciliation against existing entities"),
    (lambda o: o["types"][0].update(uri=ok.TYPE + "Other"), "Unknown organization type"),
    (lambda o: o["types"][0].update(evidence=[]), "Located source evidence required"),
]


@pytest.mark.parametrize("edit,message", ORGANIZATIONS)
def test_validate_review_organization_errors(tmp_path, edit, message):
    with pytest.raises(ValueError, match="^" + message + "$"):
        check(tmp_path, lambda b: edit(b["review"]["organizations"][0]))


def test_validate_review_rejects_duplicate_organization_ids(tmp_path):
    with pytest.raises(ValueError, match="^Unique UE organization identity and name required$"):
        check(tmp_path, lambda b: b["review"]["organizations"].append(copy.deepcopy(b["review"]["organizations"][0])))


PROJECTS = [
    (lambda p: p.update(source="ctgov"), "Project must belong to this assignment"),
    (lambda p: p.update(study_id="other"), "Project must belong to this assignment"),
    (lambda p: p.update(id=ok.UE + "studies/iati/" + ok.STUDY_ID), "Project identity must be the deterministic source-qualified URI"),
    (lambda p: p.update(source_url="nope"), "Invalid absolute identity: nope"),
    (lambda p: p.update(title=""), "Project title, historical/source status and identifier reconciliation required"),
    (lambda p: p.pop("status"), "Project title, historical/source status and identifier reconciliation required"),
    (lambda p: p.pop("identity_reconciliation"), "Project title, historical/source status and identifier reconciliation required"),
    (lambda p: p.update(status="verified-current"), "Retained evidence cannot assert verified current operation"),
    (lambda p: p.update(status="operating"), "Retained evidence cannot assert verified current operation"),
    (lambda p: p.update(identity_evidence=[]), "Located source evidence required"),
    (lambda p: p.update(relevance=[]), "Explicit relevance basis required"),
    (lambda p: p["relevance"][0].update(basis="vague"), "Reviewed relevance basis and canonical State required"),
    (lambda p: p["relevance"][0].update(state=ok.UE + "vocab/states/Other"), "Reviewed relevance basis and canonical State required"),
    (lambda p: p["relevance"][0].update(reason=""), "Reviewed relevance basis and canonical State required"),
    (lambda p: p["relevance"][0].update(evidence=[]), "Located source evidence required"),
    (lambda p: p["relevance"][0].update(interventions=[]), "Intervention attribution required"),
    (lambda p: p["relevance"][0]["interventions"][0].update(uri=ok.INTERVENTION + "Missing"), "Canonical intervention required"),
    (lambda p: p["relevance"][0]["interventions"][0].update(label=""), "Canonical intervention required"),
    (lambda p: p["relevance"][0]["interventions"][0].update(arm="both"), "Explicit treatment/comparator arm required"),
    (lambda p: p["relevance"][0]["interventions"][0].update(evidence=[]), "Located source evidence required"),
]


@pytest.mark.parametrize("edit,message", PROJECTS)
def test_validate_review_project_errors(tmp_path, edit, message):
    with pytest.raises(ValueError, match="^" + message + "$"):
        check(tmp_path, lambda b: edit(b["review"]["project"]))


ROLES = [
    (lambda r: r.update(organization_id=ok.UE + "agents/unreviewed"), "Role requires an explicitly reviewed identity and controlled role"),
    (lambda r: r.update(role=ok.ROLE + "Unknown"), "Role requires an explicitly reviewed identity and controlled role"),
    (lambda r: r.update(scope="study"), "Explicit project or intervention scope required"),
    (lambda r: r.update(scope="intervention", intervention=ok.INTERVENTION + "Other"), "Role intervention is outside reviewed project"),
    (lambda r: r.update(evidence=[]), "Located source evidence required"),
    (lambda r: r.pop("rationale"), "Role rationale required; sponsorship does not imply delivery"),
]


@pytest.mark.parametrize("edit,message", ROLES)
def test_validate_review_role_errors(tmp_path, edit, message):
    with pytest.raises(ValueError, match="^" + message + "$"):
        check(tmp_path, lambda b: edit(b["review"]["project"]["roles"][0]))


def test_validate_review_intervention_scoped_role_must_name_a_reviewed_intervention(tmp_path):
    def scope(box):
        box["review"]["project"]["roles"][0].update(scope="intervention", intervention=ok.INTERVENTION)
    assert check(tmp_path, scope)["project"]["roles"][0]["scope"] == "intervention"


def test_validate_review_needs_a_state_that_is_a_concept_in_the_states_file(tmp_path):
    def empty_states(box):
        (tmp_path / "vocabularies/states.ttl").write_text("")
    with pytest.raises(ValueError, match="^Reviewed relevance basis and canonical State required$"):
        check(tmp_path, empty_states)


def publish_agents(tmp_path, name="Example Org"):
    agents = {"organizations": [{"id": ok.ORG, "name": name}]}
    return kit.publish_store(tmp_path, "evidence/agents", {"agents.json": tx.encoded(agents)})


def test_validate_review_binds_to_the_active_identity_snapshot(tmp_path):
    cfg, item, review = setup(tmp_path)
    receipt = publish_agents(tmp_path)
    with pytest.raises(ValueError, match="^Refresh review against the active organization identity snapshot$"):
        lifecycle.validate_review(tmp_path, cfg, item, review)
    review.update(identity_transaction=receipt["transaction"])
    review["organizations"][0].pop("identifier_reconciliation")
    assert lifecycle.validate_review(tmp_path, cfg, item, review) is review


def test_validate_review_forbids_renaming_a_known_organization(tmp_path):
    cfg, item, review = setup(tmp_path)
    review["identity_transaction"] = publish_agents(tmp_path, name="Different Name")["transaction"]
    with pytest.raises(ValueError, match="^Renames/merges require the canonical identity revision publisher$"):
        lifecycle.validate_review(tmp_path, cfg, item, review)


def test_validate_review_detects_conflicting_published_identity(tmp_path):
    cfg, item, review = setup(tmp_path)
    other = ok.review(tmp_path, slice_id="slice-0", study_id="XM-EXAMPLE-0009")
    other["organizations"][0]["name"] = "Another Name"
    ok.publish_record(tmp_path, other)
    with pytest.raises(ValueError, match="^Renames/merges require the canonical identity revision publisher$"):
        lifecycle.validate_review(tmp_path, cfg, item, review)
    review["identity_transaction"] = publish_agents(tmp_path)["transaction"]
    with pytest.raises(ValueError, match="^Conflicting published organization identity$"):
        lifecycle.validate_review(tmp_path, cfg, item, review)


def test_validate_review_ignores_its_own_earlier_publication(tmp_path):
    cfg, item, review = setup(tmp_path)
    earlier = copy.deepcopy(review)
    earlier["organizations"][0]["name"] = "Old Name"
    ok.publish_record(tmp_path, earlier)
    review["identity_transaction"] = publish_agents(tmp_path)["transaction"]
    assert lifecycle.validate_review(tmp_path, cfg, item, review) is review


def test_prepare_seals_the_review_and_names_the_expected_output(tmp_path):
    cfg, item, review = setup(tmp_path)
    ref = ok.write_review(tmp_path, review)
    path = tmp_path / "reviews/r1.json"
    assert lifecycle.prepare(tmp_path, cfg, item, path) == {
        "review": ref, "reviewer": "hygiene-a", "summary": "Checked the capture",
        "expected_outputs": [lifecycle.target("slice-1")]}


def test_prepare_rejects_an_invalid_review_before_returning(tmp_path):
    cfg, item, review = setup(tmp_path)
    review["version"] = 3
    ok.write_review(tmp_path, review)
    with pytest.raises(ValueError, match="^Version, review author and substantive rationale required$"):
        lifecycle.prepare(tmp_path, cfg, item, tmp_path / "reviews/r1.json")


def payload_for(tmp_path, review):
    return {"review": ok.write_review(tmp_path, review), "reviewer": review["reviewer"]}


def test_validate_accepts_matching_reviewer_and_revalidates_content(tmp_path):
    cfg, item, review = setup(tmp_path)
    assert lifecycle.validate(tmp_path, cfg, item, payload_for(tmp_path, review)) is None
    review["disposition"] = "bogus"
    with pytest.raises(ValueError, match="^Explicit final research disposition required$"):
        lifecycle.validate(tmp_path, cfg, item, payload_for(tmp_path, review))


def test_validate_rejects_payload_reviewer_that_differs_from_the_review(tmp_path):
    cfg, item, review = setup(tmp_path)
    payload = payload_for(tmp_path, review) | {"reviewer": "someone-else"}
    with pytest.raises(ValueError, match="^Review author mismatch$"):
        lifecycle.validate(tmp_path, cfg, item, payload)


def test_validate_rejects_a_changed_review_file(tmp_path):
    cfg, item, review = setup(tmp_path)
    payload = payload_for(tmp_path, review)
    (tmp_path / "reviews/r1.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="^Stale or changed evidence/output: reviews/r1.json$"):
        lifecycle.validate(tmp_path, cfg, item, payload)


def triples(text):
    return {(str(s), str(p), o) for s, p, o in Graph().parse(data=text, format="nt")}


def test_rdf_of_an_empty_review_is_empty():
    assert lifecycle.rdf({}) == ""
    assert lifecycle.rdf({"organizations": []}) == ""


def test_rdf_of_organizations_only(tmp_path):
    org = ok.organization(tmp_path)
    text = lifecycle.rdf({"organizations": [org]})
    assert triples(text) == {
        (ok.ORG, RDF_TYPE, URIRef(PROV + "Organization")),
        (ok.ORG, SKOS + "prefLabel", Literal("Example Org")),
        (ok.ORG, SCHEMA + "additionalType", URIRef(ok.TYPE + "Ngo")),
        (ok.ORG, DCT + "description", Literal(json.dumps(org, sort_keys=True)))}
    assert text.splitlines(keepends=True) == sorted(text.splitlines(keepends=True))


def test_rdf_of_a_project_with_roles(tmp_path):
    value = ok.review(tmp_path)
    base = "https://universalevidence.com/organization-followups/" + tx.sha(tx.encoded(value))
    relevance = value["project"]["relevance"][0]
    role = value["project"]["roles"][0]
    expected = {
        (ok.PROJECT, RDF_TYPE, URIRef(SCHEMA + "Project")),
        (ok.PROJECT, DCT + "title", Literal("Example Project")),
        (ok.PROJECT, DCT + "source", URIRef(value["project"]["source_url"])),
        (ok.PROJECT, SCHEMA + "about", URIRef(base + "/relevance/0")),
        (ok.PROJECT, ok.UE + "ontology/intendedState", URIRef(ok.STATE)),
        (base + "/relevance/0", DCT + "type", Literal("explicit-stunting-objective")),
        (base + "/relevance/0", SCHEMA + "about", URIRef(ok.STATE)),
        (base + "/relevance/0", DCT + "description", Literal(json.dumps(relevance, sort_keys=True))),
        (base + "/role/0", RDF_TYPE, URIRef(SCHEMA + "Role")),
        (base + "/role/0", SCHEMA + "about", URIRef(ok.PROJECT)),
        (base + "/role/0", SCHEMA + "member", URIRef(ok.ORG)),
        (base + "/role/0", SCHEMA + "additionalType", URIRef(ok.ROLE + "Implementer")),
        (base + "/role/0", DCT + "description", Literal(json.dumps(role, sort_keys=True)))}
    assert triples(lifecycle.rdf(value)) >= expected
    assert len(triples(lifecycle.rdf(value))) == len(expected) + 4


def test_rdf_states_intent_only_for_the_explicit_objective_basis(tmp_path):
    value = ok.review(tmp_path)
    value["project"]["relevance"][0]["basis"] = "broader-nutrition"
    rows = triples(lifecycle.rdf(value))
    assert (ok.PROJECT, ok.UE + "ontology/intendedState", URIRef(ok.STATE)) not in rows
    assert (ok.PROJECT, SCHEMA + "about", ok.STATE) not in rows


def test_rdf_is_deterministic_and_content_addressed(tmp_path):
    value = ok.review(tmp_path)
    assert lifecycle.rdf(value) == lifecycle.rdf(copy.deepcopy(value))
    changed = ok.edited(value, lambda v: v["project"].update(title="Changed"))
    assert lifecycle.rdf(changed) != lifecycle.rdf(value)


def test_render_refuses_to_run_outside_execute(tmp_path):
    cfg, item, review = setup(tmp_path)
    with pytest.raises(ValueError, match="^Use organization_followups execute to hold the shared publication lock$"):
        lifecycle.render(tmp_path, cfg, item, payload_for(tmp_path, review))


def test_render_under_the_publication_lock_matches_render_record(tmp_path, monkeypatch):
    cfg, item, review = setup(tmp_path)
    payload = payload_for(tmp_path, review)
    monkeypatch.setattr(lifecycle, "_executing", True)
    assert lifecycle.render(tmp_path, cfg, item, payload) == lifecycle.render_record(tmp_path, cfg, item, payload)


def test_render_record_builds_the_exact_record_and_summary(tmp_path):
    cfg, item, review = setup(tmp_path)
    name, text, summary = lifecycle.render_record(tmp_path, cfg, item, payload_for(tmp_path, review))
    record = {"version": 1, "slice_id": "slice-1", "review": review, "rdf": lifecycle.rdf(review)}
    assert (name, text) == (lifecycle.target("slice-1"), tx.encoded(record).decode())
    assert summary == {"resolved": 1, "added": 1, "disposition": "publish"}


def test_render_record_counts_no_additions_for_nonpublication(tmp_path):
    cfg, item, review = setup(tmp_path, "out-of-scope")
    summary = lifecycle.render_record(tmp_path, cfg, item, payload_for(tmp_path, review))[2]
    assert summary == {"resolved": 1, "added": 0, "disposition": "out-of-scope"}


def test_verify_accepts_the_exact_rendered_body(tmp_path):
    cfg, item, review = setup(tmp_path)
    payload = payload_for(tmp_path, review)
    body = lifecycle.render_record(tmp_path, cfg, item, payload)[1].encode()
    assert lifecycle.verify(tmp_path, cfg, item, payload, body) is None


def test_verify_rejects_a_different_body_and_an_invalid_review(tmp_path):
    cfg, item, review = setup(tmp_path)
    payload = payload_for(tmp_path, review)
    with pytest.raises(ValueError, match="^Published record differs from reviewed output$"):
        lifecycle.verify(tmp_path, cfg, item, payload, b"{}")
    with pytest.raises(ValueError, match="^Review author mismatch$"):
        lifecycle.verify(tmp_path, cfg, item, payload | {"reviewer": "x"}, b"{}")
