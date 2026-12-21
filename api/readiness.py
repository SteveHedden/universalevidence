"""Readiness checks: can this process answer correctly, not merely respond?

Everything here is pure.  File access, the environment and the SPARQL runner
are injected, so the checks run in unit tests without Fuseki.  The HTTP route
and the real accessors live in ``api/routes/ready.py``.

Rules that keep the response safe to expose:

* a check carries a name, a status and a fixed reason code, never an exception
  message, a file's contents, a setting's value or an absolute path;
* files are named by repository-relative path, settings by variable name,
  graphs by role and expectation entries by position;
* every query is assembled from constants and from values that passed
  ``valid_iri``/``_label_literal``, and is read-only (ASK, or COUNT over a
  LIMIT-ed subquery).
"""
from __future__ import annotations

import asyncio
import json
import posixpath
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

PASS = "pass"
FAIL = "fail"
SKIPPED = "skipped"

# ---------------------------------------------------------------------------
# Registry of local inputs.  tests/test_readiness.py scans the runtime modules
# for data-file literals and fails when one is not classified here.
# ---------------------------------------------------------------------------

#: Read from disk by request handlers with no fallback.  The four crosswalk
#: files are gitignored and supplied at deploy time; the rest are tracked, and
#: checking them guards against a truncated checkout or image.
REQUIRED_FILES: tuple[str, ...] = (
    "vocabularies/crosswalks/ctgov-indicators-crosswalk.ttl",
    "vocabularies/crosswalks/ctgov-interventions-crosswalk.ttl",
    "vocabularies/crosswalks/ctgov-results-rules.ttl",
    "vocabularies/crosswalks/iati-search.ttl",
    "vocabularies/states.ttl",
    "vocabularies/interventions.ttl",
    "vocabularies/indicators.ttl",
    "vocabularies/regions.ttl",
    "vocabularies/sources.ttl",
    "vocabularies/agents.ttl",
    "vocabularies/indicator-migrations.ttl",
    "vocabularies/rules/iati-organizations.json",
    "ontology/ue.ttl",
    "config/result-sources.json",
    "api/resources/geonames-country-labels.json",
    "api/resources/indicator-migrations.json",
    "api/resources/vocabulary-replacements.json",
)

#: Used when present; otherwise the same mappings are read from the taxonomy
#: graph.  A present-but-empty file is a failure because the reader prefers
#: the file and would load zero mappings.
FUSEKI_FALLBACK_FILES: tuple[str, ...] = (
    "vocabularies/crosswalks/isrctn-states-crosswalk.ttl",
    "vocabularies/crosswalks/isrctn-interventions-crosswalk.ttl",
    "vocabularies/crosswalks/isrctn-regions-crosswalk.ttl",
    "vocabularies/crosswalks/ctgov-regions-crosswalk.ttl",
)
CTGOV_REGIONS_CROSSWALK = "vocabularies/crosswalks/ctgov-regions-crosswalk.ttl"

#: Merged into the region index when present; readers skip them when absent.
OPTIONAL_FILES: tuple[str, ...] = (
    "vocabularies/mirrors/geonames-countries-mirror.ttl",
    "vocabularies/mirrors/geonames-adm1-mirror.ttl",
)

#: Optional settings that name a file.  Unset (or empty) means the feature is
#: off, which is not a failure.  Set means the file must be there.
#: (setting, must_be_json)
CONDITIONAL_FILE_SETTINGS: tuple[tuple[str, bool], ...] = (
    ("UE_ACTORS_TTL", False),
    ("UE_ENRICHMENT_TTL", False),
    ("UE_IATI_RULES", True),
    ("UE_RESULTS_CONFIG", True),
)
VOCABULARY_ROOT_SETTING = "UE_VOCABULARY_ROOT"
VOCABULARY_ROOT_FILES = ("states.ttl", "interventions.ttl", "regions.ttl")

#: The reviewed study-project store read by /query/organizations.  It is not
#: in git.  The reader looks under this setting, or the repository root when
#: it is unset, and answers "unavailable" without both heads.  Reviewed
#: follow-up publications under the same root (a commit log beside the store)
#: are optional to the reader and are not checked.
STUDY_PROJECT_ROOT_SETTING = "UE_STUDY_PROJECT_ROOT"
STUDY_PROJECT_HEADS: tuple[str, ...] = (
    "evidence/study-implementation/head.json",
    "evidence/agents/head.json",
)

#: Optional settings whose absence switches a feature off rather than breaking
#: an answer.  Only presence is reported, never the value.
PRESENCE_SETTINGS: tuple[str, ...] = ("IATI_API_KEY", "GRAPH_EDGE_TOKEN_SECRET")

#: Settings runtime code reads that readiness deliberately does not judge:
#: tunables with safe defaults, the endpoint (exercised by the store checks),
#: a release directory no mounted route reads, and a root used only by the
#: follow-up write commands.
#: Listed so the drift test can tell "considered" from "overlooked".
UNCHECKED_SETTINGS: frozenset[str] = frozenset({
    "FUSEKI_URL",
    "CACHE_COMPRESSION_ENABLED", "CACHE_MEASURE_ENTRY_SIZES", "QUERY_V2_CACHE_MAX_ENTRIES",
    "LOCAL_QUERY_FAST_WHO_ORDER", "UE_ENRICHMENT_LIMIT",
    "IATI_LIMITER_DB", "IATI_REQUESTS_PER_DAY", "IATI_REQUESTS_PER_MINUTE",
    "UE_RESULT_RELEASE", "TEACHER_ROOT",
})

COMPACT_GRAPH_SETTING = "UE_COMPACT_RESULTS_GRAPH"
MANIFEST_SETTING = "UE_GRAPH_VERSION_MANIFEST"
TAXONOMY_VERSION_SETTING = "UE_TAXONOMY_VERSION"
DATASET_VERSION_SETTING = "UE_DATASET_VERSION"
EXPECTATIONS_SETTING = "UE_READINESS_EXPECTATIONS"
DEFAULT_MANIFEST = "data/manifests/graph-versions.json"

#: Paths the consumers resolve against the repository root.  Anything else
#: reaching the file accessors came from a setting and is resolved the way the
#: consumer resolves it (as given, relative to the working directory).
REPO_RELATIVE_PATHS: frozenset[str] = frozenset(
    REQUIRED_FILES + FUSEKI_FALLBACK_FILES + OPTIONAL_FILES + STUDY_PROJECT_HEADS + (DEFAULT_MANIFEST,)
)
MANIFEST_SCHEMA = "ue-loader-versions-v1"
EXPECTATIONS_SCHEMA = "ue-readiness-expectations-v1"

MAX_EXPECTATION_ENTRIES = 25
#: The bounded count never scans past this many triples.
MAX_MIN_TRIPLES = 1_000_000
MAX_LABEL_LENGTH = 200

QUERY_TIMEOUT_SECONDS = 2.0
TOTAL_BUDGET_SECONDS = 8.0
PASS_TTL_SECONDS = 15.0
FAIL_TTL_SECONDS = 2.0

UE_ONTOLOGY = "https://universalevidence.com/ontology/"
COMPACT_VOCABULARY = "https://universalevidence.com/compact-results/"
SKOS = "http://www.w3.org/2004/02/skos/core#"

_IRI = re.compile(r"https?://[A-Za-z0-9._~:/#%-]+")
# Same rule as scripts/compact_results.iri(); a test keeps the two in step.
_COMPACT_GRAPH = re.compile(r"https://universalevidence\.com/[A-Za-z0-9_./:#-]+")
_HEX64 = re.compile(r"[0-9a-f]{64}")

FileSize = Callable[[str], Optional[int]]
ReadText = Callable[[str], str]
RunQuery = Callable[[str, float], Any]


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"name": self.name, "status": self.status, "reason": self.reason}


@dataclass(frozen=True)
class Report:
    checks: tuple[Check, ...]

    @property
    def ready(self) -> bool:
        return bool(self.checks) and all(c.status != FAIL for c in self.checks)

    def failures(self) -> list[Check]:
        return [c for c in self.checks if c.status == FAIL]

    def body(self, *, cached: bool = False) -> dict[str, Any]:
        return {
            "status": "ready" if self.ready else "not_ready",
            "cached": cached,
            "checks": [c.as_dict() for c in self.checks],
        }


# ---------------------------------------------------------------------------
# Query construction
# ---------------------------------------------------------------------------

def valid_iri(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 500 and bool(_IRI.fullmatch(value))


def valid_compact_graph(value: object) -> bool:
    return isinstance(value, str) and bool(_COMPACT_GRAPH.fullmatch(value))


def _iri(value: str) -> str:
    if not valid_iri(value):
        raise ValueError("invalid IRI")
    return "<" + value + ">"


def _label_literal(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_LABEL_LENGTH
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)
    ):
        raise ValueError("invalid label")
    # Only '"' and '\\' can need escaping once control characters are refused,
    # and JSON escapes both the way a SPARQL string literal expects.
    return json.dumps(value, ensure_ascii=False)


def reachable_query() -> str:
    return "ASK { }"


def graph_nonempty_query(graph: str) -> str:
    return "ASK { GRAPH " + _iri(graph) + " { ?s ?p ?o } }"


def bounded_count_query(graph: str, limit: int) -> str:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_MIN_TRIPLES:
        raise ValueError("invalid limit")
    return (
        "SELECT (COUNT(*) AS ?n) WHERE { SELECT ?s WHERE { GRAPH "
        + _iri(graph)
        + " { ?s ?p ?o } } LIMIT "
        + str(limit)
        + " }"
    )


def compact_results_query(graph: str) -> str:
    """Same shape as the availability probe in scripts/compact_results.py."""
    return (
        "PREFIX c: <" + COMPACT_VOCABULARY + "> ASK { GRAPH " + _iri(graph) + " { "
        "?result a c:Result; c:row ?row; c:study ?study . "
        "?study c:metadata ?metadata . } }"
    )


def crosswalk_entries_query(graph: str) -> str:
    return (
        "PREFIX ue: <" + UE_ONTOLOGY + "> PREFIX skos: <" + SKOS + "> "
        "ASK { GRAPH " + _iri(graph) + " { ?entry a ue:CrosswalkEntry ; ue:rawText ?raw . "
        "{ ?entry skos:exactMatch ?concept } UNION { ?entry skos:closeMatch ?concept } } }"
    )


def state_concepts_query(graph: str) -> str:
    return "PREFIX ue: <" + UE_ONTOLOGY + "> ASK { GRAPH " + _iri(graph) + " { ?s a ue:State } }"


def ctgov_location_crosswalk_query(graph: str) -> str:
    return (
        "PREFIX ue: <" + UE_ONTOLOGY + "> ASK { GRAPH " + _iri(graph) + " { "
        "?entry a ue:CrosswalkEntry ; ue:rawText ?raw . "
        'FILTER(STRSTARTS(STR(?raw), "ctgov-location:v1|")) } }'
    )


def concept_label_query(graph: str, concept: str, label: str) -> str:
    return (
        "PREFIX skos: <" + SKOS + "> ASK { GRAPH " + _iri(graph) + " { "
        + _iri(concept) + " skos:prefLabel ?label . "
        "FILTER(STR(?label) = " + _label_literal(label) + ") } }"
    )


# ---------------------------------------------------------------------------
# Local files
# ---------------------------------------------------------------------------

def _size(file_size: FileSize, path: str) -> Optional[int]:
    try:
        size = file_size(path)
    except Exception:
        return None
    return size if isinstance(size, int) and not isinstance(size, bool) else None


def _file_state(file_size: FileSize, read_text: ReadText, path: str, *, parse_json: bool) -> str:
    size = _size(file_size, path)
    if size is None:
        return "missing"
    if size <= 0:
        return "empty"
    if parse_json:
        try:
            json.loads(read_text(path))
        except Exception:
            return "invalid_json"
    return "present"


def check_files(file_size: FileSize, read_text: ReadText) -> list[Check]:
    checks = []
    for path in REQUIRED_FILES:
        state = _file_state(file_size, read_text, path, parse_json=path.endswith(".json"))
        checks.append(Check("file:" + path, PASS if state == "present" else FAIL, state))
    for path in FUSEKI_FALLBACK_FILES:
        state = _file_state(file_size, read_text, path, parse_json=False)
        if state == "missing":
            checks.append(Check("file:" + path, SKIPPED, "absent_uses_taxonomy_graph"))
        else:
            checks.append(Check("file:" + path, PASS if state == "present" else FAIL, state))
    for path in OPTIONAL_FILES:
        state = _file_state(file_size, read_text, path, parse_json=False)
        if state == "missing":
            checks.append(Check("file:" + path, SKIPPED, "optional_absent"))
        else:
            checks.append(Check("file:" + path, PASS if state == "present" else FAIL, state))
    return checks


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def _setting(env: Mapping[str, str], name: str) -> str:
    return str(env.get(name) or "").strip()


def _valid_version(value: object) -> Optional[str]:
    text = str(value or "").strip().lower()
    return text if _HEX64.fullmatch(text) else None


def check_versions(env: Mapping[str, str], file_size: FileSize, read_text: ReadText) -> Check:
    """Pass exactly when api.routes.graph_v2.graph_versions() resolves both versions."""
    name = "setting:graph_versions"
    taxonomy = _valid_version(env.get(TAXONOMY_VERSION_SETTING))
    dataset = _valid_version(env.get(DATASET_VERSION_SETTING))
    if taxonomy and dataset:
        return Check(name, PASS, "versions_from_environment")
    path = _setting(env, MANIFEST_SETTING) or DEFAULT_MANIFEST
    size = _size(file_size, path)
    if size is None:
        return Check(name, FAIL, "manifest_missing")
    if size <= 0:
        return Check(name, FAIL, "manifest_empty")
    try:
        manifest = json.loads(read_text(path))
    except Exception:
        return Check(name, FAIL, "manifest_invalid_json")
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != MANIFEST_SCHEMA:
        return Check(name, FAIL, "manifest_schema_unsupported")
    if not (taxonomy or _valid_version(manifest.get("taxonomyVersion"))):
        return Check(name, FAIL, "taxonomy_version_unavailable")
    if not (dataset or _valid_version(manifest.get("datasetVersion"))):
        return Check(name, FAIL, "dataset_version_unavailable")
    return Check(name, PASS, "versions_from_manifest")


def check_settings(env: Mapping[str, str], file_size: FileSize, read_text: ReadText) -> list[Check]:
    checks = []
    compact = _setting(env, COMPACT_GRAPH_SETTING)
    if not compact:
        checks.append(Check("setting:" + COMPACT_GRAPH_SETTING, FAIL, "not_set"))
    elif not valid_compact_graph(compact):
        checks.append(Check("setting:" + COMPACT_GRAPH_SETTING, FAIL, "invalid_graph_iri"))
    else:
        checks.append(Check("setting:" + COMPACT_GRAPH_SETTING, PASS, "set"))
    checks.append(check_versions(env, file_size, read_text))
    for name, is_json in CONDITIONAL_FILE_SETTINGS:
        path = _setting(env, name)
        if not path:
            checks.append(Check("setting:" + name, SKIPPED, "not_configured"))
            continue
        state = _file_state(file_size, read_text, path, parse_json=is_json)
        checks.append(Check("setting:" + name, PASS if state == "present" else FAIL, "target_" + state))
    root = _setting(env, VOCABULARY_ROOT_SETTING)
    if not root:
        checks.append(Check("setting:" + VOCABULARY_ROOT_SETTING, SKIPPED, "not_configured"))
    else:
        states = [
            _file_state(file_size, read_text, posixpath.join(root, filename), parse_json=False)
            for filename in VOCABULARY_ROOT_FILES
        ]
        bad = next((state for state in states if state != "present"), None)
        checks.append(
            Check("setting:" + VOCABULARY_ROOT_SETTING, FAIL if bad else PASS, "target_" + (bad or "present"))
        )
    checks.append(check_study_projects(env, file_size, read_text))
    for name in PRESENCE_SETTINGS:
        present = bool(_setting(env, name))
        checks.append(Check("setting:" + name, PASS if present else SKIPPED, "set" if present else "not_configured"))
    return checks


def check_study_projects(env: Mapping[str, str], file_size: FileSize, read_text: ReadText) -> Check:
    name = "store:study-projects"
    root = _setting(env, STUDY_PROJECT_ROOT_SETTING)
    paths = [posixpath.join(root, head) if root else head for head in STUDY_PROJECT_HEADS]
    states = [_file_state(file_size, read_text, path, parse_json=True) for path in paths]
    if not root and all(state == "missing" for state in states):
        return Check(name, SKIPPED, "not_configured")
    bad = next((state for state in states if state != "present"), None)
    if bad is None and not all(_usable_head(read_text, path) for path in paths):
        bad = "incomplete"
    return Check(name, FAIL if bad else PASS, "head_" + (bad or "present"))


def _usable_head(read_text: ReadText, path: str) -> bool:
    # The least the reader needs before it can follow a head.  The checksum
    # chain behind the head is the reader's to verify, not readiness's.
    try:
        head = json.loads(read_text(path))
    except Exception:
        return False
    return isinstance(head, dict) and bool(head.get("transaction")) and isinstance(head.get("receipt"), dict)


# ---------------------------------------------------------------------------
# Expectations file
# ---------------------------------------------------------------------------

def parse_expectations(text: str, default_graph: Optional[str]) -> dict[str, list[dict[str, Any]]]:
    """Validate the expectations document; raise ValueError on anything odd."""
    try:
        data = json.loads(text)
    except Exception:
        raise ValueError("invalid_json") from None
    if not isinstance(data, dict) or data.get("schema") != EXPECTATIONS_SCHEMA:
        raise ValueError("schema_unsupported")
    if set(data) - {"schema", "description", "graphs", "concepts"}:
        raise ValueError("unknown_field")
    graphs, concepts = data.get("graphs", []), data.get("concepts", [])
    if not isinstance(graphs, list) or not isinstance(concepts, list):
        raise ValueError("invalid_shape")
    if len(graphs) > MAX_EXPECTATION_ENTRIES or len(concepts) > MAX_EXPECTATION_ENTRIES:
        raise ValueError("too_many_entries")
    if not graphs and not concepts:
        raise ValueError("no_expectations")
    parsed_graphs, parsed_concepts = [], []
    for entry in graphs:
        if not isinstance(entry, dict) or set(entry) != {"iri", "min_triples"}:
            raise ValueError("invalid_graph_entry")
        minimum = entry["min_triples"]
        if isinstance(minimum, bool) or not isinstance(minimum, int) or not 1 <= minimum <= MAX_MIN_TRIPLES:
            raise ValueError("invalid_min_triples")
        if not valid_iri(entry["iri"]):
            raise ValueError("invalid_graph_iri")
        parsed_graphs.append({"iri": entry["iri"], "min_triples": minimum})
    for entry in concepts:
        if not isinstance(entry, dict) or not {"iri", "label"} <= set(entry) or set(entry) - {"iri", "label", "graph"}:
            raise ValueError("invalid_concept_entry")
        graph = entry.get("graph", default_graph)
        if not valid_iri(entry["iri"]) or not valid_iri(graph):
            raise ValueError("invalid_concept_iri")
        try:
            _label_literal(entry["label"])
        except ValueError:
            raise ValueError("invalid_concept_label") from None
        parsed_concepts.append({"iri": entry["iri"], "label": entry["label"], "graph": graph})
    return {"graphs": parsed_graphs, "concepts": parsed_concepts}


# ---------------------------------------------------------------------------
# Fuseki
# ---------------------------------------------------------------------------

class _Queries:
    """Run bounded queries against a shared deadline; never leak the error."""

    def __init__(self, run_query: RunQuery, clock: Callable[[], float], deadline: float, timeout: float):
        self.run_query, self.clock, self.deadline, self.timeout = run_query, clock, deadline, timeout

    def _run(self, query: str) -> tuple[Any, Optional[str]]:
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            return None, "deadline_exceeded"
        try:
            return self.run_query(query, min(self.timeout, remaining)), None
        except TimeoutError:
            return None, "query_timeout"
        except Exception:
            return None, "query_failed"

    def ask(self, name: str, query: str, false_reason: str) -> Check:
        payload, error = self._run(query)
        if error:
            return Check(name, FAIL, error)
        value = payload.get("boolean") if isinstance(payload, dict) else None
        if value is True:
            return Check(name, PASS, "ok")
        if value is False:
            return Check(name, FAIL, false_reason)
        return Check(name, FAIL, "unexpected_response")

    def at_least(self, name: str, graph: str, minimum: int) -> Check:
        payload, error = self._run(bounded_count_query(graph, minimum))
        if error:
            return Check(name, FAIL, error)
        try:
            count = int(payload["results"]["bindings"][0]["n"]["value"])
        except Exception:
            return Check(name, FAIL, "unexpected_response")
        return Check(name, PASS, "ok") if count >= minimum else Check(name, FAIL, "below_minimum_triples")


def check_store(
    env: Mapping[str, str],
    graphs: Mapping[str, str],
    file_size: FileSize,
    read_text: ReadText,
    run_query: RunQuery,
    *,
    clock: Callable[[], float] = time.monotonic,
    budget: float = TOTAL_BUDGET_SECONDS,
    query_timeout: float = QUERY_TIMEOUT_SECONDS,
) -> list[Check]:
    """Check Fuseki content.  ``graphs`` maps a role to the graph IRI the query
    code uses; the role ``taxonomy`` gets the extra content probes."""
    queries = _Queries(run_query, clock, clock() + budget, query_timeout)
    taxonomy = graphs.get("taxonomy")
    compact = _setting(env, COMPACT_GRAPH_SETTING)

    # Decide the expectation plan before touching the network so a broken
    # expectations file is reported even when Fuseki is down.
    expectations_path = _setting(env, EXPECTATIONS_SETTING)
    expectations, expectations_check = None, Check("expectations", SKIPPED, "not_configured")
    if expectations_path:
        state = _file_state(file_size, read_text, expectations_path, parse_json=False)
        if state != "present":
            expectations_check = Check("expectations", FAIL, "file_" + state)
        else:
            try:
                expectations = parse_expectations(read_text(expectations_path), taxonomy)
                expectations_check = Check("expectations", PASS, "loaded")
            except ValueError as error:
                # parse_expectations raises fixed codes only.
                expectations_check = Check("expectations", FAIL, str(error))
            except Exception:
                expectations_check = Check("expectations", FAIL, "file_unreadable")

    planned: list[tuple[str, Callable[[], Check]]] = []
    invalid: list[Check] = []
    for role in sorted(graphs):
        graph, name = graphs[role], "graph:" + role
        if not valid_iri(graph):
            invalid.append(Check(name, FAIL, "invalid_graph_iri"))
            continue
        planned.append((name, lambda n=name, g=graph: queries.ask(n, graph_nonempty_query(g), "graph_empty_or_missing")))
    if not valid_iri(taxonomy):
        invalid.append(Check("graph:taxonomy:content", FAIL, "taxonomy_graph_not_configured"))
    else:
        planned.append(("graph:taxonomy:states", lambda: queries.ask(
            "graph:taxonomy:states", state_concepts_query(taxonomy), "no_state_concepts")))
        planned.append(("graph:taxonomy:crosswalk", lambda: queries.ask(
            "graph:taxonomy:crosswalk", crosswalk_entries_query(taxonomy), "no_crosswalk_entries")))
        if _size(file_size, CTGOV_REGIONS_CROSSWALK) is None:
            # Without the file the region reader requires these keys in Fuseki.
            planned.append(("graph:taxonomy:ctgov-location-crosswalk", lambda: queries.ask(
                "graph:taxonomy:ctgov-location-crosswalk", ctgov_location_crosswalk_query(taxonomy),
                "no_contextual_location_entries")))
    if valid_compact_graph(compact):
        planned.append(("graph:compact-results", lambda: queries.ask(
            "graph:compact-results", compact_results_query(compact), "graph_missing_or_no_readable_results")))
    else:
        invalid.append(Check("graph:compact-results", FAIL, "graph_not_configured"))
    if expectations:
        for index, entry in enumerate(expectations["graphs"]):
            name = f"expectation:graph[{index}]"
            planned.append((name, lambda n=name, e=entry: queries.at_least(n, e["iri"], e["min_triples"])))
        for index, entry in enumerate(expectations["concepts"]):
            name = f"expectation:concept[{index}]"
            planned.append((name, lambda n=name, e=entry: queries.ask(
                n, concept_label_query(e["graph"], e["iri"], e["label"]), "concept_or_label_not_found")))

    reachable = queries.ask("fuseki:reachable", reachable_query(), "unexpected_response")
    checks = [reachable, *invalid]
    if reachable.status == PASS:
        checks.extend(run() for _name, run in planned)
    else:
        checks.extend(Check(name, FAIL, "fuseki_unavailable") for name, _run in planned)
    checks.append(expectations_check)
    return checks


def evaluate(
    *,
    env: Mapping[str, str],
    graphs: Mapping[str, str],
    file_size: FileSize,
    read_text: ReadText,
    run_query: RunQuery,
    clock: Callable[[], float] = time.monotonic,
    budget: float = TOTAL_BUDGET_SECONDS,
    query_timeout: float = QUERY_TIMEOUT_SECONDS,
) -> Report:
    checks = [
        *check_files(file_size, read_text),
        *check_settings(env, file_size, read_text),
        *check_store(env, graphs, file_size, read_text, run_query,
                     clock=clock, budget=budget, query_timeout=query_timeout),
    ]
    return Report(tuple(checks))


# ---------------------------------------------------------------------------
# Caching gate
# ---------------------------------------------------------------------------

class ReadinessGate:
    """Serialize evaluations; reuse a pass briefly and a failure only momentarily."""

    def __init__(
        self,
        evaluator: Callable[[], Report],
        *,
        pass_ttl: float = PASS_TTL_SECONDS,
        fail_ttl: float = FAIL_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._evaluator, self._pass_ttl, self._fail_ttl, self._clock = evaluator, pass_ttl, fail_ttl, clock
        self._cached: Optional[tuple[float, Report]] = None
        self._lock: Optional[asyncio.Lock] = None

    def clear(self) -> None:
        self._cached = None

    def _fresh(self) -> Optional[Report]:
        if self._cached is None:
            return None
        stored_at, report = self._cached
        ttl = self._pass_ttl if report.ready else self._fail_ttl
        return report if self._clock() - stored_at < ttl else None

    async def report(self) -> tuple[Report, bool]:
        """Return (report, served_from_cache)."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            cached = self._fresh()
            if cached is not None:
                return cached, True
            try:
                report = await asyncio.to_thread(self._evaluator)
                if not isinstance(report, Report):
                    raise TypeError("evaluator must return a Report")
            except Exception:
                report = Report((Check("readiness", FAIL, "internal_error"),))
            self._cached = (self._clock(), report)
            return report, False
