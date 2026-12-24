"""Serialisation of values into SPARQL text, and the call paths that use it.

Rejection cases are deliberately minimal: one valid identifier with a single
disallowed character added. Nothing here needs a running triple store.
"""

from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient
import pytest

import api.main as api_main
import api.routes.graph_v2 as graph_v2_route
import api.routes.query as query_route
import api.routes.query_v2 as query_v2_route
import api.routes.results as results_route
import api.routes.taxonomy as taxonomy_route
import query_interventions as v1
import query_v2 as engine
import sparql_terms
from sparql_terms import (
    CONCEPT_AXIS_PREFIXES,
    SparqlTermError,
    concept_iri,
    is_sparql_iri,
    sparql_integer,
    sparql_iri,
    sparql_string,
)


STATE = "https://universalevidence.com/vocab/states/Stunting"
CONDITION = "https://universalevidence.com/vocab/conditions/ChildMalnutrition"
INTERVENTION = "https://universalevidence.com/vocab/interventions/NutritionEducation"
OUTCOME = "https://universalevidence.com/vocab/outcomes/ChildGrowth"
REGION = "https://sws.geonames.org/192950/"
AXIS_VALUES = {
    "state": STATE,
    "condition": CONDITION,
    "intervention": INTERVENTION,
    "outcome": OUTCOME,
    "region": REGION,
}

# One representative per character class that may not appear in an IRI.
GRAMMAR_EXCLUDED = {
    "less-than": "<",
    "greater-than": ">",
    "double-quote": '"',
    "left-brace": "{",
    "right-brace": "}",
    "pipe": "|",
    "caret": "^",
    "backtick": "`",
    "backslash": "\\",
}
CONTROL_AND_SPACE = {
    "nul": "\x00",
    "tab": "\t",
    "line-feed": "\n",
    "carriage-return": "\r",
    "unit-separator": "\x1f",
    "space": " ",
}
BEYOND_GRAMMAR = {
    "delete": "\x7f",
    "c1-control": "\x85",
    "no-break-space": " ",
    "line-separator": " ",
    "zero-width-space": "​",
}
FORBIDDEN = {**GRAMMAR_EXCLUDED, **CONTROL_AND_SPACE, **BEYOND_GRAMMAR}
FORBIDDEN_PARAMS = [pytest.param(char, id=name) for name, char in FORBIDDEN.items()]
# What the grammar itself forbids: the rule for query builders, which also take store-held identifiers.
GRAMMAR_FORBIDDEN_PARAMS = [
    pytest.param(char, id=name) for name, char in {**GRAMMAR_EXCLUDED, **CONTROL_AND_SPACE}.items()
]


def inside(value: str, character: str) -> str:
    """Place one character inside the value so that trimming cannot remove it."""
    return f"{value[:-1]}{character}{value[-1]}"


@pytest.fixture
def no_transport(monkeypatch):
    """Fail the test if any query would be sent or executed."""

    def forbidden(*_args, **_kwargs):
        raise AssertionError("no query may be built or sent for a rejected value")

    async def forbidden_async(*_args, **_kwargs):
        raise AssertionError("no query may be built or sent for a rejected value")

    monkeypatch.setattr(v1, "sparql_select", forbidden)
    monkeypatch.setattr(v1.requests, "post", forbidden)
    monkeypatch.setattr(engine, "_sparql_select", forbidden_async)
    monkeypatch.setattr(engine.httpx.AsyncClient, "post", forbidden_async)
    monkeypatch.setattr(taxonomy_route, "run_sparql", forbidden_async)
    monkeypatch.setattr(query_v2_route, "execute_query_v2", forbidden_async)
    monkeypatch.setattr(engine, "execute_query_v2", forbidden_async)
    monkeypatch.setattr(graph_v2_route, "execute_graph_v2", forbidden_async)
    monkeypatch.setattr(graph_v2_route, "execute_edge_details", forbidden_async)
    monkeypatch.setattr(query_route, "async_query_axes", forbidden_async)
    monkeypatch.setattr(
        query_route, "async_query_axes_with_metadata", forbidden_async
    )


@pytest.fixture
def client():
    return TestClient(api_main.app)


# --- sparql_iri -----------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        STATE,
        INTERVENTION,
        REGION,
        "http://id.nlm.nih.gov/mesh/D008288",
        "http://www.w3.org/2004/02/skos/core#prefLabel",
        "https://universalevidence.com/ontology/Evidence_AEA_AEARCTR-0003248",
        "https://universalevidence.com/crosswalk/aea-regions/a%20b?x=1&y=(2)#frag",
        "https://example.org/café",
    ],
)
def test_valid_iri_is_wrapped_unchanged(value):
    assert is_sparql_iri(value)
    assert sparql_iri(value) == f"<{value}>"


@pytest.mark.parametrize("character", list(BEYOND_GRAMMAR.values()), ids=list(BEYOND_GRAMMAR))
def test_store_iri_follows_the_grammar_but_concept_iri_is_stricter(character):
    # Stored study identifiers contain C1 control characters, so identifiers read
    # back from the store are held to the grammar only; request values are not.
    assert sparql_iri(inside(STATE, character)) == f"<{inside(STATE, character)}>"
    with pytest.raises(SparqlTermError):
        concept_iri("state", inside(STATE, character))


@pytest.mark.parametrize(
    "character",
    [pytest.param(char, id=name) for name, char in {**GRAMMAR_EXCLUDED, **CONTROL_AND_SPACE}.items()],
)
@pytest.mark.parametrize("position", ["appended", "inside", "prepended"])
def test_iri_with_one_forbidden_character_is_rejected(character, position):
    value = {
        "appended": STATE + character,
        "inside": inside(STATE, character),
        "prepended": character + STATE,
    }[position]
    assert not is_sparql_iri(value)
    with pytest.raises(SparqlTermError):
        sparql_iri(value)


def test_iri_with_unpaired_surrogate_is_rejected():
    with pytest.raises(SparqlTermError):
        sparql_iri(STATE + "\ud800")


@pytest.mark.parametrize(
    "value",
    ["", "Stunting", "urn:x", "ftp://example.org/x", "//example.org/x", None, 7, b"http://example.org/x"],
)
def test_iri_requires_an_absolute_http_iri_string(value):
    assert not is_sparql_iri(value)
    with pytest.raises(SparqlTermError):
        sparql_iri(value)


def test_rejection_is_a_value_error_and_does_not_echo_the_value():
    with pytest.raises(ValueError) as rejected:
        sparql_iri(STATE + "|")
    assert STATE not in str(rejected.value)


def test_v1_module_serialisers_are_the_shared_ones():
    assert v1.sparql_iri is sparql_terms.sparql_iri
    assert v1.sparql_string is sparql_terms.sparql_string
    assert v1._sparql_predicate(STATE) == f"<{STATE}>"
    assert taxonomy_route.sparql_string("a") == sparql_string("a")


# --- concept_iri ----------------------------------------------------------


@pytest.mark.parametrize("axis", sorted(AXIS_VALUES))
def test_concept_iri_returns_valid_value_unchanged(axis):
    assert concept_iri(axis, AXIS_VALUES[axis]) == AXIS_VALUES[axis]


def test_region_axis_accepts_both_region_vocabularies():
    local = "https://universalevidence.com/vocab/regions/EastAfrica"
    assert concept_iri("region", local) == local
    assert concept_iri("region", REGION) == REGION


@pytest.mark.parametrize("axis", sorted(AXIS_VALUES))
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_concept_iri_rejects_one_forbidden_character(axis, character):
    with pytest.raises(SparqlTermError):
        concept_iri(axis, AXIS_VALUES[axis] + character)
    with pytest.raises(SparqlTermError):
        concept_iri(axis, inside(AXIS_VALUES[axis], character))


@pytest.mark.parametrize(
    ("axis", "value"),
    [
        ("state", "http://universalevidence.com/vocab/states/Stunting"),
        ("state", "https://example.org/vocab/states/Stunting"),
        ("intervention", STATE),
        ("region", STATE),
        ("region", "https://example.org/192950/"),
        ("condition", "Stunting"),
        ("unknown-axis", STATE),
        ("state", None),
    ],
)
def test_concept_iri_requires_scheme_and_axis_prefix(axis, value):
    with pytest.raises(SparqlTermError):
        concept_iri(axis, value)


def test_route_prefix_table_is_the_shared_one():
    assert query_v2_route.AXIS_PREFIXES is CONCEPT_AXIS_PREFIXES
    assert set(CONCEPT_AXIS_PREFIXES) == set(engine.AXES)


# --- sparql_string --------------------------------------------------------


def literal_is_single_token(token: str) -> bool:
    """Scan a double-quoted literal; True when it closes only at its last character."""
    if len(token) < 2 or token[0] != '"' or token[-1] != '"':
        return False
    index = 1
    while index < len(token) - 1:
        character = token[index]
        if character in '"\n\r':
            return False
        if character == "\\":
            index += 1
            if index >= len(token) - 1:
                return False
        index += 1
    return index == len(token) - 1


@pytest.mark.parametrize(
    "value",
    ["", "malaria", "cash transfer", "Cote d'Ivoire", "100% (approx.) #1 <b> {x} a|b"],
)
def test_plain_text_literal_is_unchanged(value):
    assert sparql_string(value) == f'"{value}"'
    assert literal_is_single_token(sparql_string(value))


@pytest.mark.parametrize(
    ("character", "escaped"),
    [
        ('"', '\\"'),
        ("\\", "\\\\"),
        ("\n", "\\n"),
        ("\r", "\\r"),
        ("\t", "\\t"),
        ("\b", "\\b"),
        ("\f", "\\f"),
        ("\x00", "\\u0000"),
        ("\x1f", "\\u001f"),
        ("\x7f", "\\u007f"),
        ("é", "\\u00e9"),
        (" ", "\\u2028"),
    ],
)
def test_special_character_is_escaped_in_literal(character, escaped):
    for value in (character, f"a{character}", f"{character}b", f"a{character}b"):
        token = sparql_string(value)
        assert token == '"' + value.replace(character, escaped) + '"'
        assert token.isascii() and token.isprintable()
        assert literal_is_single_token(token)


def test_trailing_backslash_cannot_consume_the_closing_quote():
    token = sparql_string("a\\")
    assert token == '"a\\\\"'
    assert literal_is_single_token(token)


def test_literal_output_matches_previous_serialiser_for_well_formed_text():
    samples = [
        "",
        "plain",
        'q"q',
        "b\\b",
        "line\nbreak\r\ttab",
        "\x00\x01\x1f\x7f\x80\x9f",
        "café 中文 \U0001f600",
        "".join(chr(codepoint) for codepoint in range(0x250)),
    ]
    for sample in samples:
        assert sparql_string(sample) == json.dumps(sample)


@pytest.mark.parametrize("value", ["\ud800", "a\udfffb", None, 3, b"x"])
def test_literal_rejects_malformed_input(value):
    with pytest.raises(SparqlTermError):
        sparql_string(value)


# --- sparql_integer -------------------------------------------------------


@pytest.mark.parametrize(("value", "expected"), [(0, "0"), (25, "25"), ("50", "50")])
def test_integer_token(value, expected):
    assert sparql_integer(value) == expected


@pytest.mark.parametrize(
    "value", [True, False, None, 1.0, "1.0", "-1", "+1", " 1", "1 ", "", "1e3", "١", "0x10", -1]
)
def test_integer_rejects_non_integers_and_negatives(value):
    with pytest.raises(SparqlTermError):
        sparql_integer(value)


def test_integer_bounds():
    assert sparql_integer(5, minimum=1, maximum=5) == "5"
    with pytest.raises(SparqlTermError):
        sparql_integer(0, minimum=1)
    with pytest.raises(SparqlTermError):
        sparql_integer(6, maximum=5)


# --- canonical query (shared by /query/v2, /graph/v2 and /query/results) ---


def test_canonical_query_keeps_valid_values_unchanged():
    query = engine.canonical_query(
        {axis: [value] for axis, value in AXIS_VALUES.items()}, {}
    )
    assert query.values == {axis: (value,) for axis, value in AXIS_VALUES.items()}
    other = engine.canonical_query({"state": ["https://example.org/state/a"]}, {})
    assert other.values["state"] == ("https://example.org/state/a",)


@pytest.mark.parametrize("axis", sorted(AXIS_VALUES))
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_canonical_query_rejects_one_forbidden_character(axis, character):
    with pytest.raises(ValueError):
        engine.canonical_query({axis: [inside(AXIS_VALUES[axis], character)]}, {})


def test_canonical_query_rejects_non_iri_value():
    with pytest.raises(ValueError):
        engine.canonical_query({"state": ["Stunting"]}, {})


# --- /query/v2 and /graph/v2 request building ------------------------------


def build_v2(**overrides):
    arguments = {
        "state": [],
        "condition": [],
        "intervention": [],
        "outcome": [],
        "region": [],
        "condition_logic": "or",
        "intervention_logic": "or",
        "outcome_logic": "or",
        "region_logic": "or",
    }
    arguments.update(overrides)
    return query_v2_route.build_query_v2_request(**arguments)


def test_v2_request_keeps_valid_values_unchanged():
    query = build_v2(**{axis: [value] for axis, value in AXIS_VALUES.items()})
    assert query.values == {axis: (value,) for axis, value in AXIS_VALUES.items()}


@pytest.mark.parametrize("axis", sorted(AXIS_VALUES))
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_v2_request_rejects_one_forbidden_character(axis, character):
    with pytest.raises(query_v2_route.HTTPException) as rejected:
        build_v2(**{axis: [inside(AXIS_VALUES[axis], character)]})
    assert rejected.value.status_code == 422


@pytest.mark.parametrize("route", ["/query/v2", "/graph/v2"])
@pytest.mark.parametrize("axis", sorted(AXIS_VALUES))
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_v2_routes_return_422_without_querying(
    client, no_transport, route, axis, character
):
    response = client.get(
        route, params={axis: inside(AXIS_VALUES[axis], character)}
    )
    assert response.status_code == 422


@pytest.mark.parametrize("route", ["/query/v2", "/graph/v2"])
def test_v2_routes_reject_second_value_of_repeated_axis(client, no_transport, route):
    response = client.get(
        route, params=[("state", STATE), ("state", inside(STATE, "|"))]
    )
    assert response.status_code == 422


# --- /graph/v2/edges/{edge_id}/studies -------------------------------------


@pytest.mark.parametrize("parameter", ["edge_state", "edge_condition", "edge_intervention"])
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_edge_detail_route_returns_422_without_querying(
    client, no_transport, parameter, character
):
    edge = {"edge_state": STATE, "edge_intervention": INTERVENTION}
    if parameter == "edge_condition":
        edge = {"edge_condition": STATE, "edge_intervention": INTERVENTION}
    edge[parameter] = inside(edge[parameter], character)
    state_value = edge.get("edge_state") or edge["edge_condition"]
    edge_id = graph_v2_route.stable_evidence_edge_id(
        state_value, edge["edge_intervention"]
    )
    response = client.get(
        f"/graph/v2/edges/{edge_id}/studies", params={**edge, "state": STATE}
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "edge",
    [
        {"edge_state": "http://universalevidence.com/vocab/states/Stunting", "edge_intervention": INTERVENTION},
        {"edge_state": "https://example.org/vocab/states/Stunting", "edge_intervention": INTERVENTION},
        {"edge_state": STATE, "edge_intervention": STATE},
    ],
    ids=["state-scheme", "state-prefix", "intervention-prefix"],
)
def test_edge_detail_route_requires_axis_prefix(client, no_transport, edge):
    edge_id = graph_v2_route.stable_evidence_edge_id(
        edge["edge_state"], edge["edge_intervention"]
    )
    response = client.get(
        f"/graph/v2/edges/{edge_id}/studies", params={**edge, "state": STATE}
    )
    assert response.status_code == 422


def test_edge_detail_route_rejects_non_iri_edge_values(client, no_transport):
    edge_id = graph_v2_route.stable_evidence_edge_id("Stunting", INTERVENTION)
    response = client.get(
        f"/graph/v2/edges/{edge_id}/studies",
        params={"edge_state": "Stunting", "edge_intervention": INTERVENTION, "state": STATE},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("limit", ["0", "-1", "51", "1.5", "ten"])
def test_edge_detail_route_rejects_non_integer_or_out_of_range_limit(
    client, no_transport, limit
):
    edge_id = graph_v2_route.stable_evidence_edge_id(STATE, INTERVENTION)
    response = client.get(
        f"/graph/v2/edges/{edge_id}/studies",
        params={
            "edge_state": STATE,
            "edge_intervention": INTERVENTION,
            "state": STATE,
            "limit": limit,
        },
    )
    assert response.status_code == 422


# --- /query/results ---------------------------------------------------------


RESULT_STATE = STATE
RESULT_PARAMS = {"state": RESULT_STATE, "intervention": INTERVENTION}


@pytest.mark.parametrize("axis", ["condition", "intervention", "outcome", "region"])
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_results_route_rejects_forbidden_character_in_context(
    client, no_transport, axis, character
):
    context = json.dumps({"values": {axis: [inside(AXIS_VALUES[axis], character)]}})
    response = client.get("/query/results", params={**RESULT_PARAMS, "context": context})
    assert response.status_code == 422


@pytest.mark.parametrize("parameter", ["state", "intervention"])
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_results_route_rejects_forbidden_character_in_parameters(
    client, no_transport, parameter, character
):
    params = dict(RESULT_PARAMS)
    params[parameter] = inside(params[parameter], character)
    response = client.get("/query/results", params=params)
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("axis", "value"),
    [
        ("region", "https://example.org/192950/"),
        ("region", "urn:region"),
        ("intervention", STATE),
        ("outcome", "http://universalevidence.com/vocab/outcomes/ChildGrowth"),
    ],
)
def test_results_route_requires_axis_prefix_in_context(client, no_transport, axis, value):
    context = json.dumps({"values": {axis: [value]}})
    response = client.get("/query/results", params={**RESULT_PARAMS, "context": context})
    assert response.status_code == 422


def test_results_route_passes_valid_context_unchanged(client, monkeypatch):
    from types import SimpleNamespace

    from api.query_v2_cache import query_v2_cache

    query_v2_cache.clear()
    captured = []

    async def execute(query):
        captured.append(query)
        return SimpleNamespace(cacheable=False, payload={"results": [], "meta": {}})

    monkeypatch.setattr(engine, "execute_query_v2", execute)
    context = json.dumps(
        {"values": {"region": [REGION], "outcome": [OUTCOME]}, "logic": {"region": "and"}}
    )
    response = client.get("/query/results", params={**RESULT_PARAMS, "context": context})
    assert response.status_code == 200
    assert captured[0].values == {
        "state": (RESULT_STATE,),
        "condition": (),
        "intervention": (INTERVENTION,),
        "outcome": (OUTCOME,),
        "region": (REGION,),
    }
    assert captured[0].logic["region"] == "and"


# --- /query and /graph (v1) -------------------------------------------------


def test_v1_axes_keep_valid_values_unchanged():
    axes = query_route.build_axes_dict(
        condition=CONDITION, intervention=INTERVENTION, region=REGION
    )
    assert axes == {
        "condition": CONDITION,
        "intervention": INTERVENTION,
        "region": REGION,
    }


@pytest.mark.parametrize("axis", ["condition", "intervention", "outcome", "region", "state"])
@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_v1_axes_reject_one_forbidden_character(axis, character):
    with pytest.raises(query_route.HTTPException) as rejected:
        query_route.build_axes_dict(**{axis: inside(AXIS_VALUES[axis], character)})
    assert rejected.value.status_code == 422


@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_v1_routes_return_422_without_querying(client, no_transport, character):
    value = inside(CONDITION, character)
    assert client.get("/query", params={"condition": value}).status_code == 422
    assert client.get("/graph", params={"condition": value}).status_code == 422


def test_v1_wrong_prefix_still_returns_400(client, no_transport):
    response = client.get("/query", params={"intervention": CONDITION})
    assert response.status_code == 400


# --- v1 query builders (backstop below the routes) --------------------------


V1_AXES = ["condition", "intervention", "outcome", "state"]


@pytest.mark.parametrize("axis", V1_AXES)
def test_who_builder_embeds_valid_identifier_unchanged(axis):
    query = v1.build_who_ictrp_crosswalk_query({axis: AXIS_VALUES[axis]})
    assert f"<{AXIS_VALUES[axis]}> ." in query


@pytest.mark.parametrize("axis", V1_AXES)
@pytest.mark.parametrize("character", GRAMMAR_FORBIDDEN_PARAMS)
def test_who_builder_rejects_one_forbidden_character(axis, character):
    with pytest.raises(ValueError):
        v1.build_who_ictrp_crosswalk_query({axis: AXIS_VALUES[axis] + character})


@pytest.mark.parametrize("axis", V1_AXES)
def test_aea_builder_embeds_valid_identifier_unchanged(axis):
    query = v1.build_aea_crosswalk_sparql_query({axis: AXIS_VALUES[axis]})
    assert f"<{AXIS_VALUES[axis]}>" in query


@pytest.mark.parametrize("axis", V1_AXES)
@pytest.mark.parametrize("character", GRAMMAR_FORBIDDEN_PARAMS)
def test_aea_builder_rejects_one_forbidden_character(axis, character):
    with pytest.raises(ValueError):
        v1.build_aea_crosswalk_sparql_query({axis: AXIS_VALUES[axis] + character})


def test_aea_builder_serialises_resolved_region_identifiers(monkeypatch):
    monkeypatch.setattr(
        v1, "resolve_region_countries", lambda _region: [{"country": REGION, "iso": "KE", "name": "Kenya"}]
    )
    query = v1.build_aea_crosswalk_sparql_query({"region": REGION})
    assert f"VALUES ?region_concept {{ <{REGION}> }}" in query

    monkeypatch.setattr(
        v1, "resolve_region_countries", lambda _region: [{"country": REGION + "|", "iso": "KE", "name": "Kenya"}]
    )
    with pytest.raises(ValueError):
        v1.build_aea_crosswalk_sparql_query({"region": REGION})


def test_who_builder_serialises_country_name_as_literal(monkeypatch):
    monkeypatch.setattr(v1, "_region_is_admin1", lambda _region: False)
    name = 'Cote "d\\Ivoire'
    monkeypatch.setattr(
        v1, "resolve_region_countries", lambda _region: [{"country": REGION, "iso": "CI", "name": name}]
    )
    query = v1.build_who_ictrp_crosswalk_query({"region": REGION})
    assert f"BIND({sparql_string(name)} AS ?country)" in query

    monkeypatch.setattr(
        v1, "resolve_region_countries", lambda _region: [{"country": REGION, "iso": "KE", "name": "Kenya"}]
    )
    assert 'BIND("Kenya" AS ?country)' in v1.build_who_ictrp_crosswalk_query({"region": REGION})


def test_label_lookup_serialises_each_text_as_literal(monkeypatch):
    sent = []

    def capture(query, *_args, **_kwargs):
        sent.append(query)
        return []

    monkeypatch.setattr(v1, "sparql_select", capture)
    texts = ["cash transfer", 'say "x"', "back\\slash", "two\nlines"]
    assert v1.lookup_intervention_concepts_by_label(texts) == {}
    expected = " ".join(sparql_string(text) for text in texts)
    assert f"VALUES ?text {{ {expected} }}" in sent[0]
    assert '"cash transfer" "say \\"x\\""' in sent[0]


@pytest.mark.parametrize("character", GRAMMAR_FORBIDDEN_PARAMS)
def test_v2_selector_rejects_one_forbidden_character(character):
    with pytest.raises(ValueError):
        graph_v2_route._stored_axis_requirement("state", STATE + character)
    with pytest.raises(ValueError):
        graph_v2_route._candidate_values("state", [STATE, STATE + character])


def test_v2_selector_embeds_valid_identifier_unchanged():
    assert f"<{STATE}>" in graph_v2_route._stored_axis_requirement("state", STATE)
    assert f"<{STATE}>" in graph_v2_route._candidate_values("state", [STATE])


# --- concept label lookup in the v2 engine ----------------------------------


def _lookup_without_local_file(monkeypatch):
    sent: list[str] = []

    async def capture(query, budget):
        sent.append(query)
        return [{"kind": "label", "value": "Stunting"}]

    monkeypatch.setattr(engine, "_resolve_local_concept", lambda uri: None)
    monkeypatch.setattr(engine, "_sparql_select", capture)
    return sent


def test_concept_lookup_embeds_valid_identifier_unchanged(monkeypatch):
    sent = _lookup_without_local_file(monkeypatch)
    resolution = asyncio.run(engine._resolve_concept_uncached(STATE))
    assert resolution.label == "Stunting"
    assert len(sent) == 1
    assert f"<{STATE}> skos:prefLabel" in sent[0]
    assert sent[0].count(f"<{STATE}>") == 4


@pytest.mark.parametrize("character", GRAMMAR_FORBIDDEN_PARAMS)
def test_concept_lookup_rejects_one_forbidden_character(monkeypatch, character):
    sent = _lookup_without_local_file(monkeypatch)
    with pytest.raises(ValueError):
        asyncio.run(engine._resolve_concept_uncached(inside(STATE, character)))
    assert sent == []


# --- taxonomy search --------------------------------------------------------


@pytest.mark.parametrize("character", ['"', "\\", "\n", "\r", "\t", "\x00", " "])
def test_taxonomy_search_text_is_one_literal(character):
    text = f"mal{character}aria"
    query = taxonomy_route.build_taxonomy_query(taxonomy_route.CLASS_MAP["state"], text)
    token = sparql_string(text.lower())
    assert literal_is_single_token(token)
    assert query.count(f"CONTAINS(LCASE(STR(?label)), {token})") == 1
    baseline = taxonomy_route.build_taxonomy_query(taxonomy_route.CLASS_MAP["state"], "malaria")
    assert query.replace(token, '"malaria"') == baseline


def test_taxonomy_search_plain_text_is_unchanged():
    query = taxonomy_route.build_taxonomy_query(taxonomy_route.CLASS_MAP["state"], "Malaria")
    assert 'CONTAINS(LCASE(STR(?label)), "malaria")' in query


def test_taxonomy_route_rejects_unknown_class_without_querying(client, no_transport):
    assert client.get("/taxonomy/unknown", params={"q": "malaria"}).status_code == 400
    assert client.get("/taxonomy/unknown/tree").status_code == 400


# --- legacy country parameter and the store-read country code ----------------

REGION = "https://sws.geonames.org/1234567/"


@pytest.mark.parametrize("character", FORBIDDEN_PARAMS)
def test_v1_country_given_as_an_iri_is_held_to_the_region_rule(client, no_transport, character):
    value = inside(REGION, character)
    for route in ("/query", "/graph"):
        response = client.get(route, params={"condition": CONDITION, "country": value})
        assert response.status_code == 422


def test_v1_country_iri_outside_the_region_prefixes_is_refused(client, no_transport):
    response = client.get(
        "/query", params={"condition": CONDITION, "country": "https://example.org/place"}
    )
    assert response.status_code == 422


def test_country_code_read_from_the_store_goes_through_the_serialiser(monkeypatch):
    import query_interventions as v1

    seen = []
    monkeypatch.setattr(v1, "sparql_select", lambda query, *a, **k: seen.append(query) or [])
    code = 'A' + chr(34) + 'B'
    v1.country_name_from_iso(code)
    assert v1.sparql_string(code) in seen[0]
    assert f'"{code}"' not in seen[0]
