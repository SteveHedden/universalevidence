"""The live inventory is read with two SELECT requests through whatever session is passed in."""
import pytest

from scripts import release_guard as guard

URL = "https://store.invalid/ds/query"
GRAPH = "https://example.invalid/graph/taxonomy"
A, B = "https://example.invalid/a", "https://example.invalid/b"
BROADER = guard.SKOS + "broader"


class Reply:
    def __init__(self, rows, error=None):
        self.rows, self.error = rows, error

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        return {"results": {"bindings": [
            {"s": {"value": s}, "p": {"value": p}, "o": {"value": o}} for s, p, o in self.rows]}}


class Session:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.replies.pop(0)


def test_two_select_requests_build_the_inventory():
    session = Session(
        Reply([(A, guard.RDF_TYPE, guard.SKOS_CONCEPT), (B, guard.RDF_TYPE, guard.SKOS_CONCEPT)]),
        Reply([(B, BROADER, A), (B, "https://example.invalid/other", A)]),
    )
    inventory = guard.inventory_from_endpoint(URL, GRAPH, session=session)

    assert inventory == guard.Inventory(frozenset({A, B}), frozenset({(B, BROADER, A)}))
    assert [url for url, _ in session.calls] == [URL, URL]
    for _, kwargs in session.calls:
        assert sorted(kwargs) == ["headers", "params", "timeout"]
        assert kwargs["headers"] == {"Accept": "application/sparql-results+json"}
        assert kwargs["timeout"] == (30, 600)
        query = kwargs["params"]["query"]
        assert sorted(kwargs["params"]) == ["query"]
        assert query.startswith("SELECT ?s ?p ?o WHERE { GRAPH <" + GRAPH + "> {")


def test_the_requests_ask_for_concepts_and_then_for_every_link_predicate():
    session = Session(Reply([]), Reply([]))
    assert guard.inventory_from_endpoint(URL, GRAPH, session=session) == guard.Inventory()
    first, second = (kwargs["params"]["query"] for _, kwargs in session.calls)
    assert "?s a <" + guard.SKOS_CONCEPT + ">" in first
    listed = second.split("VALUES ?p { ")[1].split(" }")[0].split(" ")
    assert listed == ["<" + iri + ">" for iri in sorted(guard.LINK_PREDICATES)]
    assert "FILTER(isIRI(?s) && isIRI(?o))" in second


def test_a_failed_request_stops_the_read_before_the_second_query():
    session = Session(Reply([], error=RuntimeError("store unavailable")), Reply([]))
    with pytest.raises(RuntimeError, match="store unavailable"):
        guard.inventory_from_endpoint(URL, GRAPH, session=session)
    assert len(session.calls) == 1
