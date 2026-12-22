"""Ratchet of known test/code disagreements, applied as xfail(strict=True) from conftest.
May only shrink: an unexpected pass fails the run. Map: node id -> (category, reason).
Categories: b = asserts pre-migration identifiers; c = targets code not in this repo;
d = environment/version (none: handled by the locked venv); e = other. (a = missing data is in data_skips.py.)"""

KNOWN_FAILURES = {
 'tests/test_evidence_enrichment.py::test_graph_counts_details_and_cache': ('e-other', 'Code must change, not the test: api/routes/graph_v2.py does not read the enrichment store.'),
 'tests/test_evidence_enrichment.py::test_manifest_version_does_not_reset_store': ('e-other', 'Code must change, not the test: build_version_manifest has no enrichmentVersion.'),
 'tests/test_evidence_enrichment.py::test_registry_refresh_preserves_store': ('e-other', 'Code must change, not the test: load_default_graphs does not publish graph/outcomes.'),
}
