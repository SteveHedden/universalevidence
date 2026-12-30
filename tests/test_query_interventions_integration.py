import ast
import asyncio
import json
import os
import sys
import warnings
from pathlib import Path
from typing import Optional

import pytest

warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL")

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import query_interventions as qi
import load_fuseki

FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "ctgov_child_malnutrition_kenya.json"
OUTCOMES_FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "ctgov_child_malnutrition_kenya_outcomes.json"
CHALLENGE_URI = "https://universalevidence.com/vocab/conditions/ChildMalnutrition"
AEA_STUDY_URI = "https://universalevidence.com/ontology/Evidence_AEA_AEARCTR-0002019"


class MockResponse:
    def __init__(self, payload: dict, exc: Optional[Exception] = None):
        self.payload = payload
        self.exc = exc

    def json(self) -> dict:
        return self.payload

    def raise_for_status(self) -> None:
        if self.exc is not None:
            raise self.exc
        return None


def test_aea_external_url_prefers_registry_identifier_and_never_internal_uri():
    public_url = "http://www.socialscienceregistry.org/trials/11638"
    internal_uri = (
        "https://universalevidence.com/ontology/"
        "Evidence_AEA_AEARCTR-0011638"
    )

    assert qi._aea_external_url(public_url, internal_uri) == public_url
    assert qi._aea_external_url("AEARCTR-0011638") == (
        "https://www.socialscienceregistry.org/trials/11638"
    )
    assert qi._aea_external_url(None, internal_uri) == (
        "https://www.socialscienceregistry.org/trials/11638"
    )
    assert qi._aea_external_url(
        None, "https://universalevidence.com/ontology/Evidence_AEA_unknown"
    ) is None


@pytest.fixture
def ctgov_payload() -> dict:
    return json.loads(FIXTURE_PATH.read_text())


@pytest.fixture
def ctgov_outcomes_payload() -> dict:
    return json.loads(OUTCOMES_FIXTURE_PATH.read_text())


def mock_ctgov_response(payload: dict):
    def _mock_get(*_args, **_kwargs):
        return MockResponse(payload)

    return _mock_get


KENYA_URI = "https://sws.geonames.org/192950/"
AEA_GRAPH = "https://universalevidence.com/graph/aea"
WHO_ICTRP_GRAPH = "https://universalevidence.com/graph/who-ictrp"


@pytest.fixture
def kenya_regions(monkeypatch, tmp_path):
    """Point country normalisation at a one-country regions file.

    The tracked regions.ttl only holds grouping concepts; country records come from the
    GeoNames mirror, which is not in the repository. Caches are reset so the real loader
    (source_registry.load_region_uri_mapping / load_region_label_mapping) reads this file.
    """
    regions = tmp_path / "regions.ttl"
    regions.write_text(
        "@prefix skos: <http://www.w3.org/2004/02/skos/core#> .\n"
        "@prefix ue: <https://universalevidence.com/ontology/> .\n"
        f"<{KENYA_URI}> a skos:Concept, ue:Region ; skos:prefLabel \"Kenya\" ;\n"
        "    ue:iso3166Alpha2 \"KE\" ; ue:iso3166Alpha3 \"KEN\" .\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(qi, "REGIONS_PATH", regions)
    for name in (
        "_COUNTRY_NORM",
        "_COUNTRY_NORM_LOWER",
        "_COUNTRY_NORM_REVERSE",
        "_COUNTRY_URI_NORM",
        "_COUNTRY_URI_NORM_LOWER",
    ):
        monkeypatch.setattr(qi, name, None)
    monkeypatch.setattr(qi, "_LOCAL_QUERY_SEMAPHORE", asyncio.Semaphore(2))
    monkeypatch.setattr(qi, "_LIVE_API_SEMAPHORE", asyncio.Semaphore(2))
    _clear_query_caches()
    yield regions
    _clear_query_caches()


def _clear_query_caches() -> None:
    """Drop process-lifetime lookup caches so mocked SPARQL answers do not leak between tests."""
    for value in vars(qi).values():
        if callable(getattr(value, "cache_clear", None)):
            value.cache_clear()


def kenya_sparql_select(seen: list[str]):
    """Mock qi.sparql_select keyed on the current query shapes.

    The region and AEA study rows are returned only when the query names the Kenya GeoNames
    URI, so a result depends on country normalisation having produced that URI.
    """

    def _select(query: str, endpoint=None) -> list[dict[str, str]]:
        seen.append(query)
        if "gn:featureCode ?code" in query:
            return []
        if "skos:narrowerTransitive? ?country" in query:
            if f"<{KENYA_URI}>" in query:
                return [{"country": KENYA_URI, "iso": "KE", "name": "Kenya"}]
            return []
        if f"BIND(<{AEA_GRAPH}> AS ?graph)" in query:
            if f"<{KENYA_URI}>" in query:
                return [
                    {
                        "graph": AEA_GRAPH,
                        "study": AEA_STUDY_URI,
                        "source": "AEA",
                        "study_id": "AEARCTR-0002019",
                        "title": "Integrated Sanitation and Nutrition Behavior Change in Kenya",
                        "url": "http://www.socialscienceregistry.org/trials/2019",
                        "country": "Kenya",
                        "date": "2019",
                    }
                ]
            return []
        if f"BIND(<{WHO_ICTRP_GRAPH}> AS ?graph)" in query:
            return []
        if "SELECT DISTINCT ?mesh" in query:
            return [{"mesh": "http://id.nlm.nih.gov/mesh/D044342"}]
        # Enrichment and concept lookups: no extra concepts in these tests.
        if "VALUES ?study {" in query or any(
            shape in query
            for shape in (
                "SELECT ?rawText ?conceptUri",
                "SELECT ?text ?concept ?prefLabel",
                "SELECT DISTINCT ?term",
            )
        ):
            return []
        raise AssertionError(f"Unexpected SPARQL query:\n{query}")

    return _select


def test_cli_returns_merged_results_with_expected_schema(
    monkeypatch, capsys, ctgov_payload, kenya_regions
):
    seen: list[str] = []
    monkeypatch.setattr(qi, "sparql_select", kenya_sparql_select(seen))
    monkeypatch.setattr(qi.requests, "get", mock_ctgov_response(ctgov_payload))

    async def _no_isrctn(_axes):
        return []

    monkeypatch.setattr(qi, "_maybe_run_isrctn", _no_isrctn)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "query_interventions.py",
            "--condition",
            CHALLENGE_URI,
            "--country",
            "Kenya",
        ],
    )

    assert qi.main() == 0
    results = json.loads(capsys.readouterr().out)

    assert any(
        result["source"] == "AEA" and "AEARCTR-0002019" in result["study_id"]
        for result in results
    )
    assert any(
        result["source"] == "CT.gov"
        and result["url"].startswith("https://clinicaltrials.gov/study/")
        for result in results
    )
    assert all(tuple(result.keys()) == qi.RESULT_KEYS for result in results)


def test_country_code_and_name_resolve_to_same_region_and_local_results(
    monkeypatch, kenya_regions
):
    seen: list[str] = []
    monkeypatch.setattr(qi, "sparql_select", kenya_sparql_select(seen))

    async def _no_live_source(_axes):
        return []

    monkeypatch.setattr(qi, "_maybe_run_ctgov", _no_live_source)
    monkeypatch.setattr(qi, "_maybe_run_isrctn", _no_live_source)

    assert qi.normalize_country_to_region_uri("KE") == KENYA_URI
    assert qi.normalize_country_to_region_uri("Kenya") == KENYA_URI

    results_ke = asyncio.run(qi.async_query_axes({"condition": CHALLENGE_URI, "country": "KE"}))
    results_kenya = asyncio.run(
        qi.async_query_axes({"condition": CHALLENGE_URI, "country": "Kenya"})
    )

    assert [(r["source"], r["study_id"]) for r in results_ke] == [("AEA", "AEARCTR-0002019")]
    assert results_ke == results_kenya
    local_queries = [q for q in seen if f"BIND(<{AEA_GRAPH}> AS ?graph)" in q]
    assert len(local_queries) == 2
    assert all(f"<{KENYA_URI}>" in q for q in local_queries)


def test_ctgov_request_uses_full_country_name_in_locn(monkeypatch, kenya_regions):
    requests_made = []

    def _mock_get(url, params=None, **_kwargs):
        requests_made.append((url, dict(params or {})))
        return MockResponse({"studies": []})

    async def _no_results(_axes):
        return []

    monkeypatch.setattr(qi, "sparql_select", kenya_sparql_select([]))
    monkeypatch.setattr(qi.requests, "get", _mock_get)
    monkeypatch.setattr(qi, "_run_local_query_limited", _no_results)
    monkeypatch.setattr(qi, "_maybe_run_isrctn", _no_results)

    asyncio.run(qi.async_query_axes({"condition": CHALLENGE_URI, "country": "KE"}))

    assert len(requests_made) == 1
    url, params = requests_made[0]
    assert url.startswith("https://clinicaltrials.gov/")
    assert params["query.locn"] == "Kenya"
    assert params["filter.advanced"] == "AREA[ConditionMeshId]D044342"


def test_ctgov_outcomes_are_extracted_without_direction_inference(ctgov_outcomes_payload):
    mapped = qi.map_ctgov_study(ctgov_outcomes_payload["studies"][0], "KE")

    assert mapped["outcomes"] == [
        {
            "type": "reported-result",
            "measure": "Weight-for-age z-score",
            "description": "Mean change in child weight-for-age z-score.",
            "time_frame": "6 months",
            "summary_statistic": "EG000 0.42 (0.11) z-score",
        },
        {
            "type": "pre-specified-measure",
            "measure": "Clinic visits",
            "description": "Number of clinic visits during follow-up.",
            "time_frame": "6 months",
        },
        {
            "type": "adverse-event",
            "measure": "Hospitalization",
            "description": "General disorders",
            "summary_statistic": "EG000 events=2 affected=2 at risk=120",
        },
    ]
    assert all("direction" not in outcome for outcome in mapped["outcomes"])


def test_async_query_axes_rejects_empty_axes():
    # Any single axis is accepted now (see api/routes/query.py build_axes_dict); only an
    # empty request is rejected, before any SPARQL or live API work starts.
    with pytest.raises(ValueError, match="At least one query axis is required"):
        asyncio.run(qi.async_query_axes({}))


def test_resolve_region_country_uses_iso_alpha2(monkeypatch):
    def _mock_sparql_select(query):
        assert "ue:iso3166Alpha2" in query
        assert "https://sws.geonames.org/192950/" in query
        return [{"iso": "KE", "label": "Kenya"}]

    monkeypatch.setattr(qi, "sparql_select", _mock_sparql_select)

    assert qi.resolve_region_country("https://sws.geonames.org/192950/") == "KE"


def test_resolve_region_country_rejects_groupings(monkeypatch):
    monkeypatch.setattr(
        qi,
        "sparql_select",
        lambda _query: [{"label": "Sub-Saharan Africa"}],
    )

    with pytest.raises(ValueError, match="Region group queries are not supported"):
        qi.resolve_region_country("https://universalevidence.com/vocab/regions/SubSaharanAfrica")


def test_dedupe_and_sort_results_keys_on_study_and_intervention_concept():
    rutf = "https://universalevidence.com/vocab/interventions/RUTF"
    cash = "https://universalevidence.com/vocab/interventions/CashTransfers"
    results = qi.dedupe_and_sort_results(
        [
            {"source": "AEA", "study_id": "1", "title": "first", "year": 2018},
            {"source": "CT.gov", "study_id": "1", "title": "different source", "year": 2020},
            {"source": "AEA", "study_id": "1", "title": "later duplicate", "year": 2022},
            {"source": "AEA", "study_id": "2", "title": "unresolved", "year": 2019,
             "intervention_concept_uri": rutf},
            {"source": "AEA", "study_id": "2", "title": "resolved condition", "year": 2019,
             "intervention_concept_uri": rutf,
             "condition_concept_uri": "https://universalevidence.com/vocab/states/Wasting"},
            {"source": "AEA", "study_id": "2", "title": "second concept", "year": 2021,
             "intervention_concept_uri": cash},
        ]
    )

    # Key is (source, study_id, intervention concept); the first row for a key is kept unless a
    # later one resolves the condition concept; output is sorted by year, newest first.
    assert [(result["source"], result["study_id"], result["title"]) for result in results] == [
        ("AEA", "2", "second concept"),
        ("CT.gov", "1", "different source"),
        ("AEA", "2", "resolved condition"),
        ("AEA", "1", "first"),
    ]
    assert all(result["outcomes"] == [] for result in results)


def test_query_module_has_no_module_level_rdflib_import():
    # rdflib is imported lazily inside _load_crosswalk for crosswalk TTL files; it must not be
    # imported at module level, which would load it on every query-path import.
    tree = ast.parse(Path(qi.__file__).read_text())
    top_level_imports = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_level_imports.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level_imports.add(node.module.split(".")[0])
    assert "requests" in top_level_imports
    assert "rdflib" not in top_level_imports


@pytest.fixture
def loader_sources(monkeypatch, tmp_path):
    """Load from temporary raw graphs plus tracked vocabularies, with concept stamping mocked.

    The pinned taxonomy release and the raw AEA/WHO files are not in the repository, and
    stamp_concept_matches talks to Fuseki after the uploads.
    """
    aea_path = tmp_path / "aea-rct-raw.ttl"
    aea_path.write_text(
        "@prefix aea: <https://socialscienceregistry.org/schema#> .\n"
        f"<{AEA_STUDY_URI}> a aea:Trial .\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(load_fuseki, "AEA_SOURCE", aea_path)
    monkeypatch.setattr(load_fuseki, "WHO_ICTRP_SOURCE", tmp_path / "who-ictrp-raw.ttl")
    monkeypatch.setattr(
        load_fuseki,
        "DEFAULT_TAXONOMY_SOURCES",
        tuple(REPO_ROOT / "vocabularies" / name for name in ("states.ttl", "interventions.ttl", "sources.ttl")),
    )
    stamped = []
    monkeypatch.setattr(load_fuseki, "stamp_concept_matches", stamped.append)
    return stamped


def test_load_fuseki_puts_expected_named_graphs(monkeypatch, loader_sources):
    calls = []

    def _mock_put(url, data=None, headers=None, **_kwargs):
        calls.append((url, data, headers))
        return MockResponse({})

    monkeypatch.setattr(load_fuseki.requests, "put", _mock_put)

    load_fuseki.load_default_graphs("http://localhost:3030/ue/data")

    assert len(calls) == 2
    urls = [call[0] for call in calls]
    assert "graph=https%3A%2F%2Funiversalevidence.com%2Fgraph%2Faea" in urls[0]
    assert "graph=https%3A%2F%2Funiversalevidence.com%2Fgraph%2Fue-taxonomy" in urls[1]
    assert all(call[2] == {"Content-Type": "text/turtle"} for call in calls)
    assert loader_sources == ["http://localhost:3030/ue/data"]

    taxonomy_payload = calls[1][1].decode("utf-8")
    assert "ChildMalnutrition" in taxonomy_payload
    assert "InsecticideTreatedNets" in taxonomy_payload
    assert "UnderFiveMortality" in taxonomy_payload
    assert "ISRCTN Registry" in taxonomy_payload


def test_load_fuseki_conditionally_loads_who_ictrp(monkeypatch, tmp_path, loader_sources):
    who_path = tmp_path / "who-ictrp-raw.ttl"
    who_path.write_text(
        "@prefix ictrp: <https://universalevidence.com/source/who-ictrp/schema#> .\n"
        "<https://universalevidence.com/source/who-ictrp/trial/T1> "
        "a ictrp:TrialRegistration .\n",
        encoding="utf-8",
    )
    calls = []

    def _mock_put(url, data=None, headers=None, **_kwargs):
        calls.append((url, data, headers))
        return MockResponse({})

    monkeypatch.setattr(load_fuseki.requests, "put", _mock_put)
    monkeypatch.setattr(load_fuseki, "WHO_ICTRP_SOURCE", who_path)

    load_fuseki.load_default_graphs("http://localhost:3030/ue/data")

    assert len(calls) == 3
    assert "graph=https%3A%2F%2Funiversalevidence.com%2Fgraph%2Fwho-ictrp" in calls[1][0]


@pytest.mark.skipif(not os.environ.get("FUSEKI_URL"), reason="requires live Fuseki")
def test_live_fuseki_query_path_is_opt_in(monkeypatch, ctgov_payload):
    monkeypatch.setattr(qi.requests, "get", mock_ctgov_response(ctgov_payload))

    results = qi.query_interventions("Child Malnutrition", "Kenya")

    assert all(tuple(result.keys()) == qi.RESULT_KEYS for result in results)


@pytest.mark.parametrize("study_id", ["CTRI/2018/10/016193", "CTRI/2023/07/055739"])
def test_ctri_results_link_to_who_record_using_public_registration_id(study_id):
    from urllib.parse import parse_qs, urlparse

    result = qi._local_rows_to_results([{
        "graph": "https://universalevidence.com/graph/who-ictrp",
        "study_id": study_id,
        "title": "Example CTRI trial",
    }])[0]
    parsed = urlparse(result["url"])
    assert parsed.netloc == "trialsearch.who.int"
    assert parsed.path == "/Trial2.aspx"
    assert parse_qs(parsed.query) == {"TrialID": [study_id]}


def test_ctri_fix_preserves_direct_registry_links():
    assert qi._who_ictrp_external_url("NCT02761876") == "https://clinicaltrials.gov/study/NCT02761876"
    assert qi._who_ictrp_external_url("ISRCTN94319790") == "https://www.isrctn.com/ISRCTN94319790"
