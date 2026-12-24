"""Direct tests for result and loader script helpers that no default test ran.

A call trace of the default test run never entered these functions. The tests
record what the code does at present, including oddities, and do not claim it
is the intended behaviour. Every input is made up or written under pytest's
tmp_path; nothing uses the network or a database.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from rdflib import URIRef

import scripts.load_fuseki as load_fuseki
import scripts.publish_crosswalks_to_r2 as publish
import scripts.result_extraction_contract as contract

# The search engine module puts scripts/ on the import path; the identity
# module imports its neighbour by bare name and so needs that done first.
importlib.import_module("scripts.query_v2")
identity = importlib.import_module("live_result_identity")
indicator_key = importlib.import_module("ctgov_indicator_context").indicator_key

TTL_PREFIXES = """
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ue: <https://universalevidence.com/ontology/> .
@prefix gn: <http://www.geonames.org/ontology#> .
@prefix ex: <http://example.invalid/> .
"""


# --- result_extraction_contract ------------------------------------------------------


def test_number_accepts_in_range_values_and_returns_none():
    assert contract.number(5, "n") is None
    assert contract.number(0.5, "x", 0, 1) is None
    assert contract.number(3, "n", integer=True) is None


@pytest.mark.parametrize("value", [True, "5", None, float("nan"), float("inf")])
def test_number_rejects_non_finite_or_non_numeric_values(value):
    with pytest.raises(ValueError, match="^n must be a finite number$"):
        contract.number(value, "n")


def test_number_integer_flag_rejects_floats_even_whole_ones():
    with pytest.raises(ValueError, match="^n must be an integer$"):
        contract.number(2.0, "n", integer=True)


def test_number_range_limits_are_inclusive():
    contract.number(1, "n", 1, 3)
    contract.number(3, "n", 1, 3)
    with pytest.raises(ValueError, match="^n is out of range$"):
        contract.number(0, "n", 1, 3)
    with pytest.raises(ValueError, match="^n is out of range$"):
        contract.number(4, "n", 1, 3)


def reported_arm(**extra):
    arm = {
        "status": "reported",
        "arm": "Treatment",
        "timepoint": "12 weeks",
        "source_locator": "Table 2",
        "n": 20,
    }
    arm.update(extra)
    return arm


def test_validate_arm_accepts_a_reported_arm_with_counts():
    assert contract.validate_arm(reported_arm(events=4, percent=20)) is None


def test_validate_arm_accepts_continuous_statistics_with_unit_and_sd_source():
    arm = reported_arm(mean=1.5, sd=0.5, sd_source="study-sample", unit="kg")
    assert contract.validate_arm(arm) is None


@pytest.mark.parametrize("arm", [None, [], {}, {"status": "guess"}])
def test_validate_arm_requires_an_explicit_status(arm):
    with pytest.raises(ValueError, match="^Arm statistic requires an explicit status$"):
        contract.validate_arm(arm)


@pytest.mark.parametrize("key", ["arm", "timepoint", "source_locator"])
def test_validate_arm_requires_nonblank_identifying_text(key):
    arm = reported_arm()
    arm[key] = "   "
    with pytest.raises(ValueError, match=f"^Arm statistic requires {key}$"):
        contract.validate_arm(arm)
    del arm[key]
    with pytest.raises(ValueError, match=f"^Arm statistic requires {key}$"):
        contract.validate_arm(arm)


def test_validate_arm_missing_status_needs_a_reason_and_no_numbers():
    base = {"status": "not-reported", "arm": "A", "timepoint": "T", "source_locator": "L"}
    assert contract.validate_arm({**base, "reason": "not in paper"}) is None
    message = "^Missing arm statistic requires reason and no invented numbers$"
    with pytest.raises(ValueError, match=message):
        contract.validate_arm(base)
    with pytest.raises(ValueError, match=message):
        contract.validate_arm({**base, "reason": "x", "n": 5})


def test_validate_arm_reported_status_needs_some_measurement():
    arm = reported_arm()
    del arm["n"]
    with pytest.raises(ValueError, match="^Reported arm statistic requires a measurement$"):
        contract.validate_arm(arm)


def test_validate_arm_counts_must_be_whole_numbers_in_range():
    with pytest.raises(ValueError, match="^n must be an integer$"):
        contract.validate_arm(reported_arm(n=2.5))
    with pytest.raises(ValueError, match="^n is out of range$"):
        contract.validate_arm(reported_arm(n=0))
    with pytest.raises(ValueError, match="^events is out of range$"):
        contract.validate_arm(reported_arm(events=-1))


def test_validate_arm_events_need_a_denominator_and_cannot_exceed_it():
    message = "^Events require a matching denominator and cannot exceed it$"
    with pytest.raises(ValueError, match=message):
        contract.validate_arm(reported_arm(events=21))
    arm = reported_arm(events=1)
    del arm["n"]
    with pytest.raises(ValueError, match=message):
        contract.validate_arm(arm)
    assert contract.validate_arm(reported_arm(events=20)) is None


def test_validate_arm_percent_must_be_between_zero_and_one_hundred():
    assert contract.validate_arm(reported_arm(percent=100)) is None
    with pytest.raises(ValueError, match="^percent is out of range$"):
        contract.validate_arm(reported_arm(percent=100.5))


def test_validate_arm_sd_needs_known_source_and_unit_and_nonnegative_value():
    with pytest.raises(ValueError, match="^sd is out of range$"):
        contract.validate_arm(reported_arm(sd=-1, sd_source="study-sample", unit="kg"))
    with pytest.raises(ValueError, match="^SD requires its source$"):
        contract.validate_arm(reported_arm(sd=1, unit="kg"))
    with pytest.raises(ValueError, match="^SD requires its source$"):
        contract.validate_arm(reported_arm(sd=1, sd_source="guess", unit="kg"))
    with pytest.raises(ValueError, match="^Continuous arm statistic requires unit$"):
        contract.validate_arm(reported_arm(mean=2))
    with pytest.raises(ValueError, match="^mean must be a finite number$"):
        contract.validate_arm(reported_arm(mean="2", unit="kg"))


# --- live_result_identity ------------------------------------------------------------

STUDY = "NCT99999991"


def make_outcome(**extra):
    outcome = {
        "title": "Length at follow up",
        "unitOfMeasure": "cm",
        "paramType": "MEAN",
        "classes": [],
    }
    outcome.update(extra)
    return outcome


def two_cell_outcome():
    return make_outcome(
        classes=[
            {"title": "Boys", "categories": [{"title": "Low"}, {"title": "High"}]},
            {"title": "Girls", "categories": [{"title": "Low"}]},
        ]
    )


INDICATOR_TTL = """
ex:LengthIndicator a ue:Indicator ; skos:prefLabel "Length" , "Taille"@fr ;
    ue:measures ex:StateB , ex:StateA ;
    skos:definition "Defined length." ;
    skos:scopeNote "Note one" .
ex:NoStates a ue:Indicator ; skos:prefLabel "Empty" .
ex:Unlabelled a ue:Indicator ; ue:measures ex:StateA .
ex:NotAnIndicator skos:prefLabel "Skipped" .
"""


def crosswalk_ttl(entries: dict[str, list[str]]) -> str:
    lines = []
    for number_, (raw, targets) in enumerate(entries.items()):
        escaped = raw.replace("\\", "\\\\").replace('"', '\\"')
        match = " ; ".join(f"skos:exactMatch <{t}>" for t in targets)
        lines.append(f'ex:entry{number_} ue:rawText "{escaped}" ; {match} .')
    return TTL_PREFIXES + "\n".join(lines)


@pytest.fixture
def identity_root(monkeypatch, tmp_path):
    """A throw-away repository root holding small reviewed vocabularies."""
    (tmp_path / "vocabularies" / "crosswalks").mkdir(parents=True)
    monkeypatch.setattr(identity, "ROOT", tmp_path)
    identity._load.cache_clear()
    identity._interventions.cache_clear()
    identity._preferred_labels.cache_clear()
    yield tmp_path
    identity._load.cache_clear()
    identity._interventions.cache_clear()
    identity._preferred_labels.cache_clear()


def write_indicators(root: Path, mappings: dict[str, list[str]], indicators: str = INDICATOR_TTL):
    (root / "vocabularies" / "crosswalks" / "ctgov-indicators-crosswalk.ttl").write_text(
        crosswalk_ttl(mappings), encoding="utf-8"
    )
    (root / "vocabularies" / "indicators.ttl").write_text(
        TTL_PREFIXES + indicators, encoding="utf-8"
    )


LENGTH = "http://example.invalid/LengthIndicator"


def test_identity_load_reads_mappings_and_indicator_definitions(identity_root):
    write_indicators(
        identity_root,
        {"raw one": [LENGTH, "http://example.invalid/Other"], "raw two": [LENGTH]},
    )
    mappings, definitions = identity._load(
        identity.signature(
            [
                identity_root / "vocabularies/crosswalks/ctgov-indicators-crosswalk.ttl",
                identity_root / "vocabularies/indicators.ttl",
            ]
        )
    )
    assert mappings["raw one"] == {
        URIRef(LENGTH),
        URIRef("http://example.invalid/Other"),
    }
    assert set(definitions) == {
        LENGTH,
        "http://example.invalid/NoStates",
        "http://example.invalid/Unlabelled",
    }
    assert definitions[LENGTH]["states"] == [
        "http://example.invalid/StateA",
        "http://example.invalid/StateB",
    ]
    assert definitions[LENGTH]["definition"] == "Defined length."
    assert definitions[LENGTH]["scope_notes"] == ["Note one"]
    assert definitions[LENGTH]["label"] in {"Length", "Taille"}
    assert definitions["http://example.invalid/Unlabelled"]["label"] == "Unlabelled"
    assert definitions["http://example.invalid/NoStates"]["states"] == []


def test_identities_reads_the_two_files_under_the_repository_root(identity_root):
    write_indicators(identity_root, {"only": [LENGTH]})
    mappings, definitions = identity.identities()
    assert list(mappings) == ["only"]
    assert LENGTH in definitions


def indicators_for(root: Path, outcome: dict, extra_keys: dict[str, list[str]] | None = None):
    mappings = {indicator_key(STUDY, outcome): [LENGTH]}
    mappings.update(extra_keys or {})
    write_indicators(root, mappings)


def test_contextual_measure_returns_definition_with_unit_family_and_key(identity_root):
    outcome = make_outcome()
    indicators_for(identity_root, outcome)
    result = identity.contextual_measure(STUDY, outcome)
    assert result == {
        "indicator": LENGTH,
        "label": result["label"],
        "states": ["http://example.invalid/StateA", "http://example.invalid/StateB"],
        "definition": "Defined length.",
        "scope_notes": ["Note one"],
        "unit": "cm",
        "family": "length",
        "quantity": result["label"],
        "change": False,
        "contextual": True,
        "identity_key": indicator_key(STUDY, outcome),
    }


def test_contextual_measure_is_none_without_a_reviewed_mapping(identity_root):
    outcome = make_outcome()
    write_indicators(identity_root, {})
    assert identity.contextual_measure(STUDY, outcome) is None


def test_contextual_measure_is_none_when_the_mapping_has_two_targets(identity_root):
    outcome = make_outcome()
    write_indicators(
        identity_root,
        {indicator_key(STUDY, outcome): [LENGTH, "http://example.invalid/NoStates"]},
    )
    assert identity.contextual_measure(STUDY, outcome) is None


def test_contextual_measure_is_none_when_the_indicator_lacks_states(identity_root):
    outcome = make_outcome()
    write_indicators(
        identity_root, {indicator_key(STUDY, outcome): ["http://example.invalid/NoStates"]}
    )
    assert identity.contextual_measure(STUDY, outcome) is None
    write_indicators(
        identity_root, {indicator_key(STUDY, outcome): ["http://example.invalid/Missing"]}
    )
    identity._load.cache_clear()
    assert identity.contextual_measure(STUDY, outcome) is None


@pytest.mark.parametrize(
    "unit,statistic,family",
    [
        ("Z-score", "MEDIAN", "standardized_score"),
        ("  Units  on a  Scale ", "NUMBER", "score"),
        ("participants", "COUNT_OF_PARTICIPANTS", "participant_count"),
        ("percentage of participants", "NUMBER", "participant_percentage"),
        ("cm/year", "LEAST_SQUARES_MEAN", "length_rate"),
    ],
)
def test_contextual_measure_maps_unit_text_to_a_quantity_family(
    identity_root, unit, statistic, family
):
    outcome = make_outcome(unitOfMeasure=unit, paramType=statistic)
    indicators_for(identity_root, outcome)
    result = identity.contextual_measure(STUDY, outcome)
    assert result["family"] == family
    assert result["unit"] == unit


@pytest.mark.parametrize(
    "unit,statistic",
    [
        ("furlongs", "MEAN"),
        ("cm", "COUNT_OF_PARTICIPANTS"),
        ("cm", None),
        ("participants", "MEAN"),
        ("percentage of participants", "MEAN"),
    ],
)
def test_contextual_measure_refuses_unknown_units_and_mismatched_statistics(
    identity_root, unit, statistic
):
    outcome = make_outcome(unitOfMeasure=unit, paramType=statistic)
    indicators_for(identity_root, outcome)
    assert identity.contextual_measure(STUDY, outcome) is None


def test_contextual_measure_flags_explicit_change_only_for_unlabelled_single_cell(identity_root):
    unlabelled = [{"categories": [{}]}]
    outcome = make_outcome(
        title="Change from baseline in length", classes=unlabelled
    )
    indicators_for(identity_root, outcome)
    assert identity.contextual_measure(STUDY, outcome)["change"] is True

    labelled = make_outcome(
        title="Change from baseline in length",
        classes=[{"title": "Boys", "categories": [{}]}],
    )
    indicators_for(identity_root, labelled)
    identity._load.cache_clear()
    assert identity.contextual_measure(STUDY, labelled)["change"] is False

    plain = make_outcome(classes=unlabelled)
    indicators_for(identity_root, plain)
    identity._load.cache_clear()
    assert identity.contextual_measure(STUDY, plain)["change"] is False


def test_contextual_measure_reads_change_from_the_unit_text(identity_root):
    outcome = make_outcome(unitOfMeasure="Change in z score", paramType="MEAN", classes=[{"categories": [{}]}])
    indicators_for(identity_root, outcome)
    result = identity.contextual_measure(STUDY, outcome)
    assert (result["family"], result["change"]) == ("standardized_score", True)


def test_scoped_measure_uses_the_outcome_level_mapping_when_no_scoped_one_exists(identity_root):
    outcome = two_cell_outcome()
    indicators_for(identity_root, outcome)
    result = identity.scoped_measure(STUDY, outcome, 0, 0)
    assert result["identity_key"] == indicator_key(STUDY, outcome)


def test_scoped_measure_refuses_when_outcome_and_scoped_mappings_overlap(identity_root):
    outcome = two_cell_outcome()
    indicators_for(
        identity_root, outcome, {indicator_key(STUDY, outcome, 0): [LENGTH]}
    )
    assert identity.scoped_measure(STUDY, outcome, 0, 0) is None


def test_scoped_measure_prefers_a_category_mapping_and_refuses_when_class_also_maps(identity_root):
    outcome = two_cell_outcome()
    category_only = {indicator_key(STUDY, outcome, 0, 1): [LENGTH]}
    write_indicators(identity_root, category_only)
    result = identity.scoped_measure(STUDY, outcome, 0, 1)
    assert result["identity_key"] == indicator_key(STUDY, outcome, 0, 1)
    assert identity.scoped_measure(STUDY, outcome, 0, 0) is None

    both = {
        indicator_key(STUDY, outcome, 0): [LENGTH],
        indicator_key(STUDY, outcome, 0, 1): [LENGTH],
    }
    write_indicators(identity_root, both)
    identity._load.cache_clear()
    assert identity.scoped_measure(STUDY, outcome, 0, 1) is None


def test_scoped_measure_falls_back_to_a_class_level_mapping(identity_root):
    outcome = two_cell_outcome()
    write_indicators(identity_root, {indicator_key(STUDY, outcome, 1): [LENGTH]})
    result = identity.scoped_measure(STUDY, outcome, 1, 0)
    assert result["identity_key"] == indicator_key(STUDY, outcome, 1)
    assert identity.scoped_measure(STUDY, outcome, 0, 0) is None


def test_has_scoped_identity_checks_every_class_and_category(identity_root):
    outcome = two_cell_outcome()
    write_indicators(identity_root, {})
    assert identity.has_scoped_identity(STUDY, outcome) is False

    write_indicators(identity_root, {indicator_key(STUDY, outcome, 1): [LENGTH]})
    identity._load.cache_clear()
    assert identity.has_scoped_identity(STUDY, outcome) is True

    write_indicators(identity_root, {indicator_key(STUDY, outcome, 0, 1): [LENGTH]})
    identity._load.cache_clear()
    assert identity.has_scoped_identity(STUDY, outcome) is True

    write_indicators(identity_root, {indicator_key(STUDY, outcome): [LENGTH]})
    identity._load.cache_clear()
    assert identity.has_scoped_identity(STUDY, outcome) is False


def test_has_scoped_identity_is_false_for_an_outcome_without_classes(identity_root):
    write_indicators(identity_root, {})
    assert identity.has_scoped_identity(STUDY, make_outcome()) is False


def test_reviewed_interventions_lists_sorted_targets_with_labels(identity_root):
    crosswalks = identity_root / "vocabularies" / "crosswalks"
    (crosswalks / "ctgov-interventions-crosswalk.ttl").write_text(
        crosswalk_ttl(
            {
                "raw drug": [
                    "http://example.invalid/Zinc",
                    "http://example.invalid/Iron",
                    "http://example.invalid/Unlabelled",
                ]
            }
        ),
        encoding="utf-8",
    )
    (identity_root / "vocabularies" / "interventions.ttl").write_text(
        TTL_PREFIXES
        + 'ex:Zinc skos:prefLabel "Zinc supplement" .\n'
        + 'ex:Iron skos:prefLabel "Iron supplement" .\n',
        encoding="utf-8",
    )
    (identity_root / "vocabularies" / "indicators.ttl").write_text(
        TTL_PREFIXES, encoding="utf-8"
    )
    assert identity.reviewed_interventions() == {
        "raw drug": [
            ("http://example.invalid/Iron", "Iron supplement"),
            ("http://example.invalid/Unlabelled", "Unlabelled"),
            ("http://example.invalid/Zinc", "Zinc supplement"),
        ]
    }


# --- load_fuseki.build_parser --------------------------------------------------------


def test_load_fuseki_parser_defaults(monkeypatch):
    monkeypatch.delenv("UE_GRAPH_VERSION_MANIFEST", raising=False)
    args = load_fuseki.build_parser().parse_args([])
    assert args.graph_store_url == load_fuseki.DEFAULT_GRAPH_STORE_URL
    assert args.taxonomy_only is False
    assert args.skip_existing_raw is False
    assert args.version_manifest == load_fuseki.DEFAULT_VERSION_MANIFEST


def test_load_fuseki_parser_reads_flags_and_converts_the_manifest_to_a_path(tmp_path):
    manifest = tmp_path / "versions.json"
    args = load_fuseki.build_parser().parse_args(
        [
            "--graph-store-url",
            "http://database.invalid:3030/ue/data",
            "--taxonomy-only",
            "--skip-existing-raw",
            "--version-manifest",
            str(manifest),
        ]
    )
    assert args.graph_store_url == "http://database.invalid:3030/ue/data"
    assert args.taxonomy_only is True
    assert args.skip_existing_raw is True
    assert args.version_manifest == manifest


def test_load_fuseki_parser_takes_the_manifest_default_from_the_environment(monkeypatch):
    monkeypatch.setenv("UE_GRAPH_VERSION_MANIFEST", "/made/up/manifest.json")
    args = load_fuseki.build_parser().parse_args([])
    assert args.version_manifest == Path("/made/up/manifest.json")


def test_load_fuseki_parser_rejects_unknown_options():
    with pytest.raises(SystemExit):
        load_fuseki.build_parser().parse_args(["--drop-everything"])


# --- publish_crosswalks_to_r2._print_local_list --------------------------------------


def test_print_local_list_prints_one_tab_separated_line_per_file_and_a_count(
    tmp_path, capsys
):
    first = tmp_path / "a.ttl"
    first.write_bytes(b"abc")
    second = tmp_path / "b.ttl"
    second.write_bytes(b"")
    objects = [
        publish.CanonicalObject("vocab/a.ttl", first, "active/a.ttl"),
        publish.CanonicalObject("vocab/b.ttl", second, "active/b.ttl"),
    ]
    publish._print_local_list(objects)
    assert capsys.readouterr().out == (
        "vocab/a.ttl\tactive/a.ttl\t3\t"
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\n"
        "vocab/b.ttl\tactive/b.ttl\t0\t"
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855\n"
        "canonical_count\t2\n"
    )


def test_print_local_list_with_no_files_prints_only_the_count(capsys):
    publish._print_local_list([])
    assert capsys.readouterr().out == "canonical_count\t0\n"
