"""Direct tests of the check that a submitted batch still matches the work it was claimed for."""
import importlib

import pytest

importlib.import_module("scripts.query_v2")
enrichment = importlib.import_module("evidence_enrichment")

STUDY = "https://example.invalid/studies/one"


def work(records, identity="local-key"):
    return {"records": records, "identity": identity}


def batch(records, study=STUDY):
    return {"study": {"id": study, "records": [{"source": s, "record_id": r} for s, r in records]}}


def test_claim_matches_registry_labels_to_their_short_keys():
    claimed = [{"source": "CT.gov", "study_id": "NCT99999991"}, {"source": "ISRCTN", "study_id": 99999991}]
    submitted = batch([("ctgov", "NCT99999991"), ("isrctn", "99999991"), ("aea", "extra")])
    assert enrichment.validate_claim(work(claimed), submitted) is None


def test_claim_keeps_an_unlisted_source_name_as_given():
    claimed = [{"source": "other-registry", "study_id": "X1"}]
    assert enrichment.validate_claim(work(claimed), batch([("other-registry", "X1")])) is None


@pytest.mark.parametrize("records", [[("isrctn", "NCT99999991")], [("ctgov", "NCT99999992")], [("CT.gov", "NCT99999991")], []])
def test_claim_rejects_a_batch_that_drops_a_claimed_record(records):
    claimed = [{"source": "CT.gov", "study_id": "NCT99999991"}]
    with pytest.raises(ValueError, match="does not preserve the claimed registry records"):
        enrichment.validate_claim(work(claimed), batch(records))


def test_claim_rejects_a_changed_identity_only_when_the_identity_is_a_web_address():
    with pytest.raises(ValueError, match="changes the claimed verified study identity"):
        enrichment.validate_claim(work([], identity="https://example.invalid/studies/two"), batch([]))
    assert enrichment.validate_claim(work([], identity=STUDY), batch([])) is None
    assert enrichment.validate_claim(work([], identity="local-key"), batch([])) is None
