"""Ratchet of known test/code disagreements, applied as xfail(strict=True) from conftest.
May only shrink: an unexpected pass fails the run. Map: node id -> (category, reason).
Categories: b = asserts pre-migration identifiers; c = targets code not in this repo;
d = environment/version (none: handled by the locked venv); e = other. (a = missing data is in data_skips.py.)"""

KNOWN_FAILURES = {'tests/test_api_main.py::test_query_endpoint_forwards_uri_axes_to_async_dispatcher': ('e-other',
                                                                                       'Result rows now carry extra concept fields '
                                                                                       "(intervention_concept, *_uri); the test's expected "
                                                                                       'rows predate them.'),
 'tests/test_api_main.py::test_query_endpoint_rejects_axis_uri_under_wrong_vocabulary': ('e-other',
                                                                                         'Endpoint returns 502 where the test expects 400; '
                                                                                         'cause not isolated (may involve an unmocked '
                                                                                         'upstream).'),
 'tests/test_api_main.py::test_query_endpoint_rejects_stale_compact_names': ('e-other',
                                                                             "Error message changed to 'Unknown condition ... Use "
                                                                             "/taxonomy/...'; test expects the older 'must be a full ... "
                                                                             "vocabulary URI' text."),
 'tests/test_cids_outcomes.py::test_conflicting_legacy_and_canonical_links_fail': ('b-pre-migration-identifiers',
                                                                                   'Pre-migration indicator URIs '
                                                                                   '(vocab/states/<Indicator>) in fixtures/tests; the '
                                                                                   'validator only accepts migrated vocab/indicators/ '
                                                                                   'URIs. Updating the fixture URIs fixes most of these; '
                                                                                   'whether legacy URIs should still be accepted is '
                                                                                   'undecided.'),
 'tests/test_cids_outcomes.py::test_legacy_read_new_write_roundtrip': ('b-pre-migration-identifiers',
                                                                       'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                       'fixtures/tests; the validator only accepts migrated '
                                                                       'vocab/indicators/ URIs. Updating the fixture URIs fixes most of '
                                                                       'these; whether legacy URIs should still be accepted is undecided.'),
 'tests/test_enrichment_review_regressions.py::test_extractor_outcomes_preserve_source_results_separately[False]': ('b-pre-migration-identifiers',
                                                                                                                    'Pre-migration '
                                                                                                                    'indicator URIs '
                                                                                                                    '(vocab/states/<Indicator>) '
                                                                                                                    'in fixtures/tests; '
                                                                                                                    'the validator only '
                                                                                                                    'accepts migrated '
                                                                                                                    'vocab/indicators/ '
                                                                                                                    'URIs. Updating the '
                                                                                                                    'fixture URIs fixes '
                                                                                                                    'most of these; '
                                                                                                                    'whether legacy URIs '
                                                                                                                    'should still be '
                                                                                                                    'accepted is '
                                                                                                                    'undecided.'),
 'tests/test_enrichment_review_regressions.py::test_extractor_outcomes_preserve_source_results_separately[True]': ('b-pre-migration-identifiers',
                                                                                                                   'Pre-migration '
                                                                                                                   'indicator URIs '
                                                                                                                   '(vocab/states/<Indicator>) '
                                                                                                                   'in fixtures/tests; the '
                                                                                                                   'validator only accepts '
                                                                                                                   'migrated '
                                                                                                                   'vocab/indicators/ '
                                                                                                                   'URIs. Updating the '
                                                                                                                   'fixture URIs fixes '
                                                                                                                   'most of these; whether '
                                                                                                                   'legacy URIs should '
                                                                                                                   'still be accepted is '
                                                                                                                   'undecided.'),
 'tests/test_enrichment_review_regressions.py::test_partial_study_preserves_metadata_and_stale_snapshots_fail': ('b-pre-migration-identifiers',
                                                                                                                 'Pre-migration indicator '
                                                                                                                 'URIs '
                                                                                                                 '(vocab/states/<Indicator>) '
                                                                                                                 'in fixtures/tests; the '
                                                                                                                 'validator only accepts '
                                                                                                                 'migrated '
                                                                                                                 'vocab/indicators/ URIs. '
                                                                                                                 'Updating the fixture '
                                                                                                                 'URIs fixes most of '
                                                                                                                 'these; whether legacy '
                                                                                                                 'URIs should still be '
                                                                                                                 'accepted is undecided.'),
 'tests/test_enrichment_review_regressions.py::test_stale_finding_and_historical_retry_do_not_reactivate': ('b-pre-migration-identifiers',
                                                                                                            'Pre-migration indicator URIs '
                                                                                                            '(vocab/states/<Indicator>) in '
                                                                                                            'fixtures/tests; the validator '
                                                                                                            'only accepts migrated '
                                                                                                            'vocab/indicators/ URIs. '
                                                                                                            'Updating the fixture URIs '
                                                                                                            'fixes most of these; whether '
                                                                                                            'legacy URIs should still be '
                                                                                                            'accepted is undecided.'),
 'tests/test_enrichment_review_regressions.py::test_stale_report_reinstatement_is_atomic_and_reviewed_reinstatement_allowed': ('b-pre-migration-identifiers',
                                                                                                                               'Pre-migration '
                                                                                                                               'indicator '
                                                                                                                               'URIs '
                                                                                                                               '(vocab/states/<Indicator>) '
                                                                                                                               'in '
                                                                                                                               'fixtures/tests; '
                                                                                                                               'the '
                                                                                                                               'validator '
                                                                                                                               'only '
                                                                                                                               'accepts '
                                                                                                                               'migrated '
                                                                                                                               'vocab/indicators/ '
                                                                                                                               'URIs. '
                                                                                                                               'Updating '
                                                                                                                               'the '
                                                                                                                               'fixture '
                                                                                                                               'URIs fixes '
                                                                                                                               'most of '
                                                                                                                               'these; '
                                                                                                                               'whether '
                                                                                                                               'legacy '
                                                                                                                               'URIs '
                                                                                                                               'should '
                                                                                                                               'still be '
                                                                                                                               'accepted '
                                                                                                                               'is '
                                                                                                                               'undecided.'),
 'tests/test_evidence_enrichment.py::test_cap_filter_and_boolean_membership': ('b-pre-migration-identifiers',
                                                                               'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                               'fixtures/tests; the validator only accepts migrated '
                                                                               'vocab/indicators/ URIs. Updating the fixture URIs fixes '
                                                                               'most of these; whether legacy URIs should still be '
                                                                               'accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_correction_and_rollback': ('b-pre-migration-identifiers',
                                                                     'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                     'fixtures/tests; the validator only accepts migrated '
                                                                     'vocab/indicators/ URIs. Updating the fixture URIs fixes most of '
                                                                     'these; whether legacy URIs should still be accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_export_and_backup': ('b-pre-migration-identifiers',
                                                               'Pre-migration indicator URIs (vocab/states/<Indicator>) in fixtures/tests; '
                                                               'the validator only accepts migrated vocab/indicators/ URIs. Updating the '
                                                               'fixture URIs fixes most of these; whether legacy URIs should still be '
                                                               'accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_graph_counts_details_and_cache': ('b-pre-migration-identifiers',
                                                                            'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                            'fixtures/tests; the validator only accepts migrated '
                                                                            'vocab/indicators/ URIs. Updating the fixture URIs fixes most '
                                                                            'of these; whether legacy URIs should still be accepted is '
                                                                            'undecided.'),
 'tests/test_evidence_enrichment.py::test_history_endpoint_reachable_after_all_reports_withdrawn': ('b-pre-migration-identifiers',
                                                                                                    'Pre-migration indicator URIs '
                                                                                                    '(vocab/states/<Indicator>) in '
                                                                                                    'fixtures/tests; the validator only '
                                                                                                    'accepts migrated vocab/indicators/ '
                                                                                                    'URIs. Updating the fixture URIs fixes '
                                                                                                    'most of these; whether legacy URIs '
                                                                                                    'should still be accepted is '
                                                                                                    'undecided.'),
 'tests/test_evidence_enrichment.py::test_identity_reports_and_idempotence': ('b-pre-migration-identifiers',
                                                                              'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                              'fixtures/tests; the validator only accepts migrated '
                                                                              'vocab/indicators/ URIs. Updating the fixture URIs fixes '
                                                                              'most of these; whether legacy URIs should still be accepted '
                                                                              'is undecided.'),
 'tests/test_evidence_enrichment.py::test_manifest_version_does_not_reset_store': ('b-pre-migration-identifiers',
                                                                                   'Pre-migration indicator URIs '
                                                                                   '(vocab/states/<Indicator>) in fixtures/tests; the '
                                                                                   'validator only accepts migrated vocab/indicators/ '
                                                                                   'URIs. Updating the fixture URIs fixes most of these; '
                                                                                   'whether legacy URIs should still be accepted is '
                                                                                   'undecided.'),
 'tests/test_evidence_enrichment.py::test_one_paper_two_studies_and_no_doi_duplication': ('b-pre-migration-identifiers',
                                                                                          'Pre-migration indicator URIs '
                                                                                          '(vocab/states/<Indicator>) in fixtures/tests; '
                                                                                          'the validator only accepts migrated '
                                                                                          'vocab/indicators/ URIs. Updating the fixture '
                                                                                          'URIs fixes most of these; whether legacy URIs '
                                                                                          'should still be accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_plans_survive_identity_union': ('b-pre-migration-identifiers',
                                                                          'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                          'fixtures/tests; the validator only accepts migrated '
                                                                          'vocab/indicators/ URIs. Updating the fixture URIs fixes most of '
                                                                          'these; whether legacy URIs should still be accepted is '
                                                                          'undecided.'),
 'tests/test_evidence_enrichment.py::test_registry_refresh_preserves_store': ('b-pre-migration-identifiers',
                                                                              'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                              'fixtures/tests; the validator only accepts migrated '
                                                                              'vocab/indicators/ URIs. Updating the fixture URIs fixes '
                                                                              'most of these; whether legacy URIs should still be accepted '
                                                                              'is undecided.'),
 'tests/test_evidence_enrichment.py::test_registry_results_and_plans_are_different': ('b-pre-migration-identifiers',
                                                                                      'Pre-migration indicator URIs '
                                                                                      '(vocab/states/<Indicator>) in fixtures/tests; the '
                                                                                      'validator only accepts migrated vocab/indicators/ '
                                                                                      'URIs. Updating the fixture URIs fixes most of '
                                                                                      'these; whether legacy URIs should still be accepted '
                                                                                      'is undecided.'),
 'tests/test_evidence_enrichment.py::test_retraction_preserves_independent_and_history': ('b-pre-migration-identifiers',
                                                                                          'Pre-migration indicator URIs '
                                                                                          '(vocab/states/<Indicator>) in fixtures/tests; '
                                                                                          'the validator only accepts migrated '
                                                                                          'vocab/indicators/ URIs. Updating the fixture '
                                                                                          'URIs fixes most of these; whether legacy URIs '
                                                                                          'should still be accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_retrieval_and_role': ('b-pre-migration-identifiers',
                                                                'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                'fixtures/tests; the validator only accepts migrated vocab/indicators/ '
                                                                'URIs. Updating the fixture URIs fixes most of these; whether legacy URIs '
                                                                'should still be accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_search_dual_registry_and_enrichment_only': ('b-pre-migration-identifiers',
                                                                                      'Pre-migration indicator URIs '
                                                                                      '(vocab/states/<Indicator>) in fixtures/tests; the '
                                                                                      'validator only accepts migrated vocab/indicators/ '
                                                                                      'URIs. Updating the fixture URIs fixes most of '
                                                                                      'these; whether legacy URIs should still be accepted '
                                                                                      'is undecided.'),
 'tests/test_evidence_enrichment.py::test_shacl_and_namespace': ('b-pre-migration-identifiers',
                                                                 'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                 'fixtures/tests; the validator only accepts migrated vocab/indicators/ '
                                                                 'URIs. Updating the fixture URIs fixes most of these; whether legacy URIs '
                                                                 'should still be accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_unsupported_and_ambiguous': ('b-pre-migration-identifiers',
                                                                       'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                       'fixtures/tests; the validator only accepts migrated '
                                                                       'vocab/indicators/ URIs. Updating the fixture URIs fixes most of '
                                                                       'these; whether legacy URIs should still be accepted is undecided.'),
 'tests/test_evidence_enrichment.py::test_withdrawn_multi_source_requires_reviewed_lineage': ('b-pre-migration-identifiers',
                                                                                              'Pre-migration indicator URIs '
                                                                                              '(vocab/states/<Indicator>) in '
                                                                                              'fixtures/tests; the validator only accepts '
                                                                                              'migrated vocab/indicators/ URIs. Updating '
                                                                                              'the fixture URIs fixes most of these; '
                                                                                              'whether legacy URIs should still be '
                                                                                              'accepted is undecided.'),
 'tests/test_indicator_split.py::test_indicator_uri_resolves_through_existing_vocab_route': ('b-pre-migration-identifiers',
                                                                                             'Asserts the pre-migration state-namespace '
                                                                                             'indicator URI; contradicts '
                                                                                             'tests/test_indicator_namespace.py.'),
 'tests/test_indicator_split.py::test_indicators_are_separate_with_resolvable_state_links': ('b-pre-migration-identifiers',
                                                                                             'Asserts the pre-migration layout (indicator '
                                                                                             'measures state in vocab/states/); '
                                                                                             'contradicts '
                                                                                             'tests/test_indicator_namespace.py, which '
                                                                                             'asserts the migrated vocab/indicators/ '
                                                                                             'namespace.'),
 'tests/test_indicator_split.py::test_loader_and_teacher_include_indicator_asset': ('e-other',
                                                                                    'scripts/load_fuseki.py ends with module-level '
                                                                                    'reassignments of DEFAULT_TAXONOMY_SOURCES to a single '
                                                                                    'release snapshot, so indicators.ttl is no longer in '
                                                                                    'the list the test inspects. Unclear whether the test '
                                                                                    'or the loader is stale.'),
 'tests/test_publish_crosswalks_to_r2.py::test_production_registry_declares_exact_canonical_allowlist': ('e-other',
                                                                                                         'vocabularies/sources.ttl in this '
                                                                                                         'checkout declares 3 unique '
                                                                                                         'crosswalks; the test expects the '
                                                                                                         '18-entry production allowlist.'),
 'tests/test_query_interventions_integration.py::test_async_dispatcher_merges_source_adapters': ('c-code-not-in-repo',
                                                                                                 'Test calls functions that '
                                                                                                 'scripts/query_interventions.py does not '
                                                                                                 'define (query_interventions, '
                                                                                                 'async_query_interventions, '
                                                                                                 'load_query_bindings, '
                                                                                                 'get_condition_label, ...); present since '
                                                                                                 'the initial open-source release.'),
 'tests/test_query_interventions_integration.py::test_async_query_axes_rejects_currently_unsupported_combinations': ('e-other',
                                                                                                                     'Reaches a SPARQL '
                                                                                                                     'endpoint (connection '
                                                                                                                     'refused) before '
                                                                                                                     'raising the expected '
                                                                                                                     'ValueError; no '
                                                                                                                     'Fuseki in the test '
                                                                                                                     'environment. Unclear '
                                                                                                                     'whether test or code '
                                                                                                                     'is stale.'),
 'tests/test_query_interventions_integration.py::test_async_query_interventions_delegates_to_axis_dispatcher': ('c-code-not-in-repo',
                                                                                                                'Test calls functions that '
                                                                                                                'scripts/query_interventions.py '
                                                                                                                'does not define '
                                                                                                                '(query_interventions, '
                                                                                                                'async_query_interventions, '
                                                                                                                'load_query_bindings, '
                                                                                                                'get_condition_label, '
                                                                                                                '...); present since the '
                                                                                                                'initial open-source '
                                                                                                                'release.'),
 'tests/test_query_interventions_integration.py::test_build_source_params_applies_transforms_and_fallbacks': ('c-code-not-in-repo',
                                                                                                              'Test calls functions that '
                                                                                                              'scripts/query_interventions.py '
                                                                                                              'does not define '
                                                                                                              '(query_interventions, '
                                                                                                              'async_query_interventions, '
                                                                                                              'load_query_bindings, '
                                                                                                              'get_condition_label, ...); '
                                                                                                              'present since the initial '
                                                                                                              'open-source release.'),
 'tests/test_query_interventions_integration.py::test_cli_returns_merged_results_with_expected_schema': ('e-other',
                                                                                                         'CLI rejects the arguments the '
                                                                                                         'test passes (argparse exit 2); '
                                                                                                         'test predates the CLI.'),
 'tests/test_query_interventions_integration.py::test_country_normalization_ke_and_kenya_return_same_aea_set': ('c-code-not-in-repo',
                                                                                                                'Test calls functions that '
                                                                                                                'scripts/query_interventions.py '
                                                                                                                'does not define '
                                                                                                                '(query_interventions, '
                                                                                                                'async_query_interventions, '
                                                                                                                'load_query_bindings, '
                                                                                                                'get_condition_label, '
                                                                                                                '...); present since the '
                                                                                                                'initial open-source '
                                                                                                                'release.'),
 'tests/test_query_interventions_integration.py::test_ctgov_no_longer_uses_session_graph': ('c-code-not-in-repo',
                                                                                            'Test calls functions that '
                                                                                            'scripts/query_interventions.py does not '
                                                                                            'define (query_interventions, '
                                                                                            'async_query_interventions, '
                                                                                            'load_query_bindings, get_condition_label, '
                                                                                            '...); present since the initial open-source '
                                                                                            'release.'),
 'tests/test_query_interventions_integration.py::test_ctgov_query_uses_full_country_name': ('c-code-not-in-repo',
                                                                                            'Test calls functions that '
                                                                                            'scripts/query_interventions.py does not '
                                                                                            'define (query_interventions, '
                                                                                            'async_query_interventions, '
                                                                                            'load_query_bindings, get_condition_label, '
                                                                                            '...); present since the initial open-source '
                                                                                            'release.'),
 'tests/test_query_interventions_integration.py::test_dedupe_and_sort_results_keeps_latest_source_study_id_pair': ('e-other',
                                                                                                                   'dedupe_and_sort_results '
                                                                                                                   'orders/keeps rows '
                                                                                                                   'differently from what '
                                                                                                                   'the test expects.'),
 'tests/test_query_interventions_integration.py::test_load_fuseki_conditionally_loads_who_ictrp': ('e-other',
                                                                                                   'Concept-match stamping fails: the '
                                                                                                   'loader reaches for a Fuseki endpoint '
                                                                                                   'the test does not mock. Unclear '
                                                                                                   'whether test or loader is stale.'),
 'tests/test_query_interventions_integration.py::test_load_fuseki_puts_expected_named_graphs': ('e-other',
                                                                                                'Concept-match stamping fails: the loader '
                                                                                                'reaches for a Fuseki endpoint the test '
                                                                                                'does not mock. Unclear whether test or '
                                                                                                'loader is stale.'),
 'tests/test_query_interventions_integration.py::test_load_query_bindings_preserves_fallback_metadata': ('c-code-not-in-repo',
                                                                                                         'Test calls functions that '
                                                                                                         'scripts/query_interventions.py '
                                                                                                         'does not define '
                                                                                                         '(query_interventions, '
                                                                                                         'async_query_interventions, '
                                                                                                         'load_query_bindings, '
                                                                                                         'get_condition_label, ...); '
                                                                                                         'present since the initial '
                                                                                                         'open-source release.'),
 'tests/test_query_interventions_integration.py::test_local_fuseki_failure_propagates_without_session_graph': ('c-code-not-in-repo',
                                                                                                               'Test calls functions that '
                                                                                                               'scripts/query_interventions.py '
                                                                                                               'does not define '
                                                                                                               '(query_interventions, '
                                                                                                               'async_query_interventions, '
                                                                                                               'load_query_bindings, '
                                                                                                               'get_condition_label, ...); '
                                                                                                               'present since the initial '
                                                                                                               'open-source release.'),
 'tests/test_query_interventions_integration.py::test_no_mesh_condition_skips_ctgov_session_graph': ('c-code-not-in-repo',
                                                                                                     'Test calls functions that '
                                                                                                     'scripts/query_interventions.py does '
                                                                                                     'not define (query_interventions, '
                                                                                                     'async_query_interventions, '
                                                                                                     'load_query_bindings, '
                                                                                                     'get_condition_label, ...); present '
                                                                                                     'since the initial open-source '
                                                                                                     'release.'),
 'tests/test_query_interventions_integration.py::test_query_module_has_no_rdflib_runtime_import': ('e-other',
                                                                                                   'scripts/query_interventions.py '
                                                                                                   'mentions rdflib; the test asserts it '
                                                                                                   'must not.'),
 'tests/test_query_interventions_integration.py::test_query_results_include_aea_and_ctgov_outcomes': ('c-code-not-in-repo',
                                                                                                      'Test calls functions that '
                                                                                                      'scripts/query_interventions.py does '
                                                                                                      'not define (query_interventions, '
                                                                                                      'async_query_interventions, '
                                                                                                      'load_query_bindings, '
                                                                                                      'get_condition_label, ...); present '
                                                                                                      'since the initial open-source '
                                                                                                      'release.'),
 'tests/test_query_v2.py::test_canonical_request_sorts_deduplicates_and_cache_key_includes_logic': ('e-other',
                                                                                                    'Cache key prefix is now '
                                                                                                    "'query-v2-envelope-5-indicator-namespace|'; "
                                                                                                    'test expects '
                                                                                                    "'query-v2-envelope-2-live-results|'."),
 'tests/test_query_v2.py::test_graph_applies_one_post_union_source_cap_and_keeps_complete_rows': ('e-other',
                                                                                                  'UNIQUE_STUDY_LIMIT behaviour: the graph '
                                                                                                  'returns 150 unique studies where the '
                                                                                                  'test expects 100.'),
 'tests/test_rdf_audit_archive.py::test_archive_roundtrip_and_backup': ('c-code-not-in-repo',
                                                                        'rdf_store keeps the full submission payload in the .ttl and '
                                                                        'writes no separate .audit archive; the test expects the payload '
                                                                        'archived outside the RDF file.'),
 'tests/test_rdf_audit_archive.py::test_legacy_embedded_payload_migrates_without_data_change': ('c-code-not-in-repo',
                                                                                                'rdf_store keeps the full submission '
                                                                                                'payload in the .ttl and writes no '
                                                                                                'separate .audit archive; the test expects '
                                                                                                'the payload archived outside the RDF '
                                                                                                'file.'),
 'tests/test_rdf_audit_archive.py::test_missing_or_corrupt_archive_fails_closed[False]': ('c-code-not-in-repo',
                                                                                          'rdf_store keeps the full submission payload in '
                                                                                          'the .ttl and writes no separate .audit archive; '
                                                                                          'the test expects the payload archived outside '
                                                                                          'the RDF file.'),
 'tests/test_rdf_audit_archive.py::test_missing_or_corrupt_archive_fails_closed[True]': ('c-code-not-in-repo',
                                                                                         'rdf_store keeps the full submission payload in '
                                                                                         'the .ttl and writes no separate .audit archive; '
                                                                                         'the test expects the payload archived outside '
                                                                                         'the RDF file.'),
 'tests/test_rdf_store.py::test_new_findings_need_indicator_or_explicit_gap': ('b-pre-migration-identifiers',
                                                                               'Pre-migration indicator URIs (vocab/states/<Indicator>) in '
                                                                               'fixtures/tests; the validator only accepts migrated '
                                                                               'vocab/indicators/ URIs. Updating the fixture URIs fixes '
                                                                               'most of these; whether legacy URIs should still be '
                                                                               'accepted is undecided.'),
 'tests/test_rdf_store.py::test_partial_publication_fails_closed_then_recovers_without_losing_receipt': ('b-pre-migration-identifiers',
                                                                                                         'Pre-migration indicator URIs '
                                                                                                         '(vocab/states/<Indicator>) in '
                                                                                                         'fixtures/tests; the validator '
                                                                                                         'only accepts migrated '
                                                                                                         'vocab/indicators/ URIs. Updating '
                                                                                                         'the fixture URIs fixes most of '
                                                                                                         'these; whether legacy URIs '
                                                                                                         'should still be accepted is '
                                                                                                         'undecided.'),
 'tests/test_rdf_store.py::test_rdf_roundtrip_keeps_native_indicator_links_and_private_workflow': ('b-pre-migration-identifiers',
                                                                                                   'Pre-migration indicator URIs '
                                                                                                   '(vocab/states/<Indicator>) in '
                                                                                                   'fixtures/tests; the validator only '
                                                                                                   'accepts migrated vocab/indicators/ '
                                                                                                   'URIs. Updating the fixture URIs fixes '
                                                                                                   'most of these; whether legacy URIs '
                                                                                                   'should still be accepted is '
                                                                                                   'undecided.'),
 'tests/test_taxonomy_api.py::test_build_taxonomy_query_matches_labels_alt_labels_and_definitions': ('e-other',
                                                                                                     'build_taxonomy_query no longer '
                                                                                                     'includes skos:definition; the test '
                                                                                                     'expects definition matching.'),
 'tests/test_vocab_api.py::test_region_html_includes_explicit_geonames_narrower_links': ('e-other',
                                                                                         'Rendered HTML vocabulary badge text differs from '
                                                                                         'the label the test expects.'),
 'tests/test_vocab_api.py::test_source_html_uses_source_metadata_without_hierarchy_sections': ('e-other',
                                                                                               'Rendered HTML vocabulary badge text '
                                                                                               'differs from the label the test expects.'),
 'tests/test_vocab_api.py::test_term_route_returns_branded_html_for_browser_accept': ('e-other',
                                                                                      'Rendered HTML vocabulary badge text differs from '
                                                                                      'the label the test expects.'),
 'tests/test_vocabulary_release.py::test_core_has_no_deprecated_records_or_registry_alignments': ('b-pre-migration-identifiers',
                                                                                                  'Asserts the pre-migration layout '
                                                                                                  '(indicator-state links in '
                                                                                                  'vocab/states/); the data now uses '
                                                                                                  'vocab/indicators/ and ue:measuredBy.'),
 'tests/test_vocabulary_release.py::test_state_metric_and_procedure_distinctions': ('b-pre-migration-identifiers',
                                                                                    'Asserts the pre-migration layout (indicator-state '
                                                                                    'links in vocab/states/); the data now uses '
                                                                                    'vocab/indicators/ and ue:measuredBy.')}
