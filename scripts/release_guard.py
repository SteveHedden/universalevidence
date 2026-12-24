"""Stop a data load that would silently remove published content.

The guard compares what is live with what a load would publish. It lists every
concept and every hierarchy or mapping link that is live and absent from the
candidate. Each one must appear in a reviewed removals file, or the guard
fails. It only reads; it never writes to a store.

    python scripts/release_guard.py \
        --live-export ue-taxonomy.nt.gz \
        --candidate vocabularies/subjects.ttl vocabularies/states.ttl \
        --removals removals.json
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

SKOS = "http://www.w3.org/2004/02/skos/core#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
SKOS_CONCEPT = SKOS + "Concept"
LINK_PREDICATES = frozenset(
    SKOS + name
    for name in (
        "broader",
        "exactMatch",
        "closeMatch",
        "broadMatch",
        "narrowMatch",
        "relatedMatch",
    )
)
_IRI_TRIPLE = re.compile(r"^<([^>]*)>\s+<([^>]*)>\s+<([^>]*)>\s*\.\s*$")

Triple = tuple[str, str, str]


class RemovalGuardError(RuntimeError):
    """Raised when a load would remove content that no reviewed list allows."""


@dataclass(frozen=True)
class Inventory:
    concepts: frozenset[str] = frozenset()
    links: frozenset[Triple] = frozenset()


@dataclass(frozen=True)
class GuardReport:
    removed_concepts: tuple[str, ...]
    removed_links: tuple[Triple, ...]
    unlisted_concepts: tuple[str, ...]
    unlisted_links: tuple[Triple, ...]
    live: Inventory = field(repr=False, default=Inventory())
    candidate: Inventory = field(repr=False, default=Inventory())

    @property
    def ok(self) -> bool:
        return not self.unlisted_concepts and not self.unlisted_links

    def summary(self) -> str:
        return (
            f"live: {len(self.live.concepts)} concepts, {len(self.live.links)} links; "
            f"candidate: {len(self.candidate.concepts)} concepts, "
            f"{len(self.candidate.links)} links; "
            f"removed: {len(self.removed_concepts)} concepts, "
            f"{len(self.removed_links)} links; "
            f"not in the reviewed removals: {len(self.unlisted_concepts)} concepts, "
            f"{len(self.unlisted_links)} links"
        )


def inventory_from_triples(triples: Iterable[Triple]) -> Inventory:
    """Collect concepts and links from (subject, predicate, object) IRI triples."""
    concepts: set[str] = set()
    links: set[Triple] = set()
    for subject, predicate, obj in triples:
        if predicate == RDF_TYPE and obj == SKOS_CONCEPT:
            concepts.add(subject)
        elif predicate in LINK_PREDICATES:
            links.add((subject, predicate, obj))
    return Inventory(frozenset(concepts), frozenset(links))


def _ntriples_lines(path: Path) -> Iterator[Triple]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            match = _IRI_TRIPLE.match(line)
            if match:
                yield match.group(1), match.group(2), match.group(3)


def _rdflib_triples(paths: Iterable[Path]) -> Iterator[Triple]:
    from rdflib import Graph, URIRef

    for path in paths:
        graph = Graph()
        graph.parse(path)
        for subject, predicate, obj in graph:
            if isinstance(subject, URIRef) and isinstance(obj, URIRef):
                yield str(subject), str(predicate), str(obj)


def inventory_from_files(paths: Iterable[Path]) -> Inventory:
    """Read N-Triples (optionally gzipped) by line, and anything else with rdflib."""
    paths = [Path(path) for path in paths]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"guard input not found: {', '.join(missing)}")

    def triples() -> Iterator[Triple]:
        for path in paths:
            if path.name.endswith((".nt", ".nt.gz")):
                yield from _ntriples_lines(path)
            else:
                yield from _rdflib_triples([path])

    return inventory_from_triples(triples())


def inventory_from_turtle_payload(payload: bytes) -> Inventory:
    from rdflib import Graph, URIRef

    graph = Graph()
    graph.parse(data=payload, format="turtle")
    return inventory_from_triples(
        (str(s), str(p), str(o))
        for s, p, o in graph
        if isinstance(s, URIRef) and isinstance(o, URIRef)
    )


def inventory_from_endpoint(query_url: str, graph_uri: str, session=None) -> Inventory:
    """Read the live inventory with SELECT queries only."""
    import requests

    http = session or requests
    predicates = " ".join(f"<{iri}>" for iri in sorted(LINK_PREDICATES))
    queries = (
        f"SELECT ?s ?p ?o WHERE {{ GRAPH <{graph_uri}> {{ ?s a <{SKOS_CONCEPT}> . "
        f"BIND(<{RDF_TYPE}> AS ?p) BIND(<{SKOS_CONCEPT}> AS ?o) }} }}",
        f"SELECT ?s ?p ?o WHERE {{ GRAPH <{graph_uri}> {{ VALUES ?p {{ {predicates} }} "
        f"?s ?p ?o . FILTER(isIRI(?s) && isIRI(?o)) }} }}",
    )

    def triples() -> Iterator[Triple]:
        for query in queries:
            response = http.get(
                query_url,
                params={"query": query},
                headers={"Accept": "application/sparql-results+json"},
                timeout=(30, 600),
            )
            response.raise_for_status()
            for row in response.json()["results"]["bindings"]:
                yield row["s"]["value"], row["p"]["value"], row["o"]["value"]

    return inventory_from_triples(triples())


def load_removals(path: Path | None) -> Inventory:
    """Read a reviewed removals file: {"concepts": [iri], "links": [[s, p, o]]}."""
    if path is None:
        return Inventory()
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return Inventory(
        frozenset(payload.get("concepts", ())),
        frozenset(tuple(link) for link in payload.get("links", ())),
    )


def compare(live: Inventory, candidate: Inventory, allowed: Inventory = Inventory()) -> GuardReport:
    removed_concepts = live.concepts - candidate.concepts
    removed_links = live.links - candidate.links
    return GuardReport(
        removed_concepts=tuple(sorted(removed_concepts)),
        removed_links=tuple(sorted(removed_links)),
        unlisted_concepts=tuple(sorted(removed_concepts - allowed.concepts)),
        unlisted_links=tuple(sorted(removed_links - allowed.links)),
        live=live,
        candidate=candidate,
    )


def require_no_unlisted_removals(
    live: Inventory, candidate: Inventory, allowed: Inventory = Inventory()
) -> GuardReport:
    report = compare(live, candidate, allowed)
    if not report.ok:
        examples = list(report.unlisted_concepts[:5]) or [
            " ".join(link) for link in report.unlisted_links[:5]
        ]
        raise RemovalGuardError(
            "Refusing to load: live content would be removed that is not in the "
            f"reviewed removals. {report.summary()}. First examples: {examples}"
        )
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Check that a data load removes nothing outside a reviewed list."
    )
    live = parser.add_mutually_exclusive_group(required=True)
    live.add_argument("--live-export", type=Path, nargs="+", help="Export of the live graph.")
    live.add_argument("--live-query-url", help="SPARQL query endpoint, read with SELECT only.")
    parser.add_argument(
        "--graph", default="https://universalevidence.com/graph/ue-taxonomy",
        help="Named graph to read when --live-query-url is used.",
    )
    parser.add_argument("--candidate", type=Path, nargs="+", required=True)
    parser.add_argument("--removals", type=Path, help="Reviewed removals file (JSON).")
    parser.add_argument(
        "--write-removed", type=Path,
        help="Write everything that would be removed to this file, for review.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    live = (
        inventory_from_files(args.live_export)
        if args.live_export
        else inventory_from_endpoint(args.live_query_url, args.graph)
    )
    candidate = inventory_from_files(args.candidate)
    report = compare(live, candidate, load_removals(args.removals))
    if args.write_removed:
        args.write_removed.write_text(
            json.dumps(
                {"concepts": report.removed_concepts, "links": report.removed_links},
                indent=2,
            ),
            encoding="utf-8",
        )
    print(report.summary())
    if not report.ok:
        print("REFUSED: content would be removed that is not in the reviewed removals.")
        return 1
    print("OK: nothing is removed outside the reviewed removals.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
