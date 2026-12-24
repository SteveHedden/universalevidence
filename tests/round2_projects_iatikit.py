"""Shared fixtures for the IATI crosswalk and search tests (holds no tests of its own)."""
import importlib
from pathlib import Path

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
actors = importlib.import_module("scripts.iati_actors")
crosswalk = importlib.import_module("scripts.iati_crosswalk")

BASE = "https://universalevidence.com/vocab/"
STATE = BASE + "states/Stunting"
INTERVENTION = BASE + "interventions/Supplement"
OTHER_INTERVENTION = BASE + "interventions/Cash"
CODE_PREFIX = "https://example.invalid/codes/"
CODE_URI = CODE_PREFIX + "2.1"
IQ = "https://universalevidence.com/source/iati/config#"

PREFIXES = f"""@prefix dcat: <http://www.w3.org/ns/dcat#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix ue: <https://universalevidence.com/ontology/> .
@prefix iq: <{IQ}> .
"""

SOURCES = PREFIXES + """
<https://universalevidence.com/vocab/sources/iati> dcat:accessService iq:api ;
    ue:fieldMapping iq:title, iq:description, iq:tag ;
    iq:searchCrosswalk "vocabularies/crosswalks/search.ttl" .
iq:api dcat:endpointURL <https://api.iatistandard.org/datastore/activity/select> .
ue:ConditionAxis ue:targetFile "vocabularies/states.ttl" .
ue:InterventionAxis ue:targetFile "vocabularies/interventions.ttl" .
iq:title ue:sourceField "title" ; iq:queryField "title_narrative" ; iq:valueKind "narrative" ;
    iq:enabled "true" ; ue:crosswalk "vocabularies/crosswalks/narrative.ttl" ;
    ue:feedsAxis ue:ConditionAxis, ue:InterventionAxis .
iq:description ue:sourceField "description" ; iq:queryField "description_narrative" ; iq:valueKind "narrative" ;
    iq:enabled "true" ; ue:crosswalk "vocabularies/crosswalks/narrative.ttl" ;
    ue:feedsAxis ue:ConditionAxis, ue:InterventionAxis .
iq:tag ue:sourceField "tag" ; iq:queryField "tag_code" ; iq:vocabularyField "tag_vocabulary" ;
    iq:valueKind "code" ; iq:enabled "true" ; iq:reviewStatus "approved" ; iq:vocabularyCode "3" ;
    iq:defaultVocabulary "" ; iq:conceptPrefix "https://example.invalid/codes/" ;
    dcterms:references <https://example.invalid/codes/2.1> ; dcterms:subject <https://universalevidence.com/vocab/states/Stunting> ;
    ue:feedsAxis ue:ConditionAxis .
"""

STATES = PREFIXES + """
<https://universalevidence.com/vocab/states/Stunting> a ue:State ; skos:exactMatch <https://example.invalid/codes/2.1> .
"""
INTERVENTIONS = PREFIXES + """
<https://universalevidence.com/vocab/interventions/Supplement> a ue:Intervention .
<https://universalevidence.com/vocab/interventions/Cash> a ue:Intervention .
"""


def entry(name, raw, concept=INTERVENTION, predicate="skos:exactMatch", extra="", status="approved"):
    return (f'<https://example.invalid/entries/{name}> a ue:CrosswalkEntry ; ue:rawText "{raw}" ; iq:reviewStatus "{status}" ;\n'
            f'    dcterms:creator "reviewer" ; dcterms:date "2026-01-01" ; dcterms:description "why" ; dcterms:source "src" ;\n'
            f'    {predicate} <{concept}> {extra}.\n')


def narrative_entries():
    return PREFIXES + entry("one", "oral supplements") + entry("two", "stunted growth", STATE, "skos:closeMatch")


def lab(root, monkeypatch, sources=SOURCES, narrative=None, states=STATES, interventions=INTERVENTIONS):
    """Write a self-contained vocabulary tree under root and point the taxonomy reader at it."""
    root = Path(root)
    vocab = root / "vocabularies"
    (vocab / "crosswalks").mkdir(parents=True, exist_ok=True)
    (vocab / "sources.ttl").write_text(sources)
    (vocab / "states.ttl").write_text(states)
    (vocab / "interventions.ttl").write_text(interventions)
    (vocab / "crosswalks/narrative.ttl").write_text(narrative if narrative is not None else narrative_entries())
    monkeypatch.setattr(actors, "VOCABULARY_ROOT", vocab)
    actors.taxonomy.cache_clear()
    return root


SEARCH = PREFIXES + f"""
<https://example.invalid/search/state> a ue:CrosswalkEntry ; iq:reviewStatus "approved" ;
    dcterms:creator "reviewer" ; dcterms:date "2026-01-01" ; dcterms:description "why" ; dcterms:source "src" ;
    iq:axis "state" ; iq:concept "{STATE}" ; iq:matchKind "mention" ;
    iq:phrase "stunting", "stunted growth" ; iq:binding iq:title, iq:description .
<https://example.invalid/search/intervention> a ue:CrosswalkEntry ; iq:reviewStatus "approved" ;
    dcterms:creator "reviewer" ; dcterms:date "2026-01-01" ; dcterms:description "why" ; dcterms:source "src" ;
    iq:axis "intervention" ; iq:concept "{INTERVENTION}" ; iq:matchKind "mention" ;
    iq:phrase "oral supplements" ; iq:binding iq:title, iq:description .
"""


def search_entry(name="extra", axis="state", concept=STATE, kind="mention", phrases=('"p"',), bindings=("iq:title",),
                 status="approved"):
    parts = [f'<https://example.invalid/search/{name}> a ue:CrosswalkEntry ; iq:reviewStatus "{status}" ;',
             '    dcterms:creator "reviewer" ; dcterms:date "2026-01-01" ; dcterms:description "why" ; dcterms:source "src" ;',
             f'    iq:axis "{axis}" ; iq:concept "{concept}" ; iq:matchKind "{kind}" ;']
    if phrases:
        parts.append("    iq:phrase " + ", ".join(phrases) + " ;")
    if bindings:
        parts.append("    iq:binding " + ", ".join(bindings) + " ;")
    return "\n".join(parts) + " .\n"


def activity_doc(identity="activity-a", text="We provide oral supplements to prevent stunting in children.",
                 ref="XM-ORG-1", name="Example Implementer", role="4", updated=None):
    from datetime import datetime, timezone

    def narrative(value, **attrs):
        return {**attrs, "narrative": [{"text()": value}]}
    stamp = updated or datetime.now(timezone.utc).isoformat()
    raw = {"@last-updated-datetime": stamp, "iati-identifier": [{"text()": identity}],
           "title": [narrative("Nutrition project")], "description": [narrative(text)],
           "reporting-org": [narrative("Example Publisher", **{"@ref": "XM-PUB-1"})],
           "participating-org": [narrative(name, **{"@ref": ref, "@role": role})],
           "activity-status": [{"@code": "2"}],
           "activity-date": [{"@type": "2", "@iso-date": "2025-01-01"}, {"@type": "3", "@iso-date": "2099-01-01"}],
           "recipient-country": [narrative("Kenya", **{"@code": "KE"})]}
    return {"iati_json": {"iati-activity": [raw]}}


def page(docs, total=None):
    return {"response": {"docs": docs, "numFound": len(docs) if total is None else total}, "responseHeader": {"status": 0}}
