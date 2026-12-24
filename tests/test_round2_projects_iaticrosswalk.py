"""Direct tests for iati_crosswalk: one, SearchCrosswalk construction, get, query and support."""
import importlib

import pytest
from rdflib import Graph, Literal, URIRef

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
kit = importlib.import_module("round2_projects_iatikit")
cw = kit.crosswalk
SKOS_EXACT = "http://www.w3.org/2004/02/skos/core#exactMatch"
SKOS_CLOSE = "http://www.w3.org/2004/02/skos/core#closeMatch"
TITLE, DESCRIPTION, TAG = kit.IQ + "title", kit.IQ + "description", kit.IQ + "tag"


def build(tmp_path, monkeypatch, **kwargs):
    lab_args = {k: kwargs.pop(k) for k in ("sources", "narrative", "states", "interventions") if k in kwargs}
    root = kit.lab(tmp_path, monkeypatch, **lab_args)
    return cw.SearchCrosswalk(root=root, **kwargs)


def swapped(old, new):
    assert old in kit.SOURCES
    return kit.SOURCES.replace(old, new)


def test_one_returns_the_single_value_as_text():
    graph = Graph()
    subject, predicate = URIRef("https://example.invalid/s"), URIRef("https://example.invalid/p")
    graph.add((subject, predicate, Literal(5)))
    assert cw.one(graph, subject, predicate) == "5"
    assert cw.one(graph, subject, predicate, "fallback") == "5"


def test_one_uses_the_default_only_when_nothing_is_stated():
    graph = Graph()
    subject, predicate = URIRef("https://example.invalid/s"), URIRef("https://example.invalid/p")
    assert cw.one(graph, subject, predicate, "fallback") == "fallback"
    with pytest.raises(ValueError, match="^Expected one source/crosswalk value: https://example.invalid/p$"):
        cw.one(graph, subject, predicate)
    with pytest.raises(ValueError, match="^Expected one source/crosswalk value: https://example.invalid/p$"):
        cw.one(graph, subject, predicate, None)


def test_one_rejects_several_values_even_with_a_default():
    graph = Graph()
    subject, predicate = URIRef("https://example.invalid/s"), URIRef("https://example.invalid/p")
    graph.add((subject, predicate, Literal("a")))
    graph.add((subject, predicate, Literal("b")))
    with pytest.raises(ValueError, match="^Expected one source/crosswalk value: https://example.invalid/p$"):
        cw.one(graph, subject, predicate, "fallback")


def mention(binding, source, phrase, entry, match=SKOS_EXACT):
    return {"binding": binding, "entry": entry, "field": source + "_narrative", "kind": "mention", "match": match,
            "phrase": phrase, "source": source}


def test_construction_builds_rules_from_narrative_and_code_bindings(tmp_path, monkeypatch):
    book = build(tmp_path, monkeypatch)
    entries = "https://example.invalid/entries/"
    code = {"binding": TAG, "code": "2.1", "default": "", "entry": kit.CODE_URI, "field": "tag_code", "kind": "code",
            "match": SKOS_EXACT, "publisher": "", "source": "tag", "version": "", "vocabulary": "3",
            "vocabulary_field": "tag_vocabulary", "vocabulary_uri": ""}
    assert book.rules == {
        ("intervention", kit.INTERVENTION): {"concept": kit.INTERVENTION, "terms": [
            mention(DESCRIPTION, "description", "oral supplements", entries + "one"),
            mention(TITLE, "title", "oral supplements", entries + "one")]},
        ("state", kit.STATE): {"concept": kit.STATE, "terms": [
            mention(DESCRIPTION, "description", "stunted growth", entries + "two", SKOS_CLOSE), code,
            mention(TITLE, "title", "stunted growth", entries + "two", SKOS_CLOSE)]}}
    assert book.forward == {"oral supplements": {kit.INTERVENTION}, "stunted growth": {kit.STATE}}
    assert (book.unsupported, book.candidate_review) == (set(), False)


def test_construction_version_hashes_every_file_read_in_path_order(tmp_path, monkeypatch):
    import hashlib
    book = build(tmp_path, monkeypatch)
    vocab = tmp_path.resolve() / "vocabularies"
    files = {str(vocab / name): (vocab / name).read_bytes()
             for name in ("sources.ttl", "states.ttl", "interventions.ttl", "crosswalks/narrative.ttl")}
    expected = hashlib.sha256(b"iati-source-entries-2\0" + b"\0".join(files[k] for k in sorted(files))).hexdigest()
    assert book.version == expected


def test_construction_version_changes_when_a_file_changes(tmp_path, monkeypatch):
    first = build(tmp_path, monkeypatch).version
    (tmp_path / "vocabularies/states.ttl").write_text(kit.STATES + "# edited\n")
    assert cw.SearchCrosswalk(root=tmp_path).version != first


def test_construction_accepts_explicit_sources_and_crosswalk_paths(tmp_path, monkeypatch):
    root = kit.lab(tmp_path, monkeypatch, narrative="this is not turtle")
    other = tmp_path / "elsewhere.ttl"
    other.write_text(kit.PREFIXES + kit.entry("only", "feeding bars"))
    book = cw.SearchCrosswalk(root / "vocabularies/sources.ttl", other, root=root)
    assert set(book.rules) == {("intervention", kit.INTERVENTION), ("state", kit.STATE)}
    assert [t["phrase"] for t in book.rules["intervention", kit.INTERVENTION]["terms"]] == ["feeding bars"] * 2
    assert book.forward == {"feeding bars": {kit.INTERVENTION}}


def test_construction_skips_disabled_narrative_bindings_without_reading_them(tmp_path, monkeypatch):
    sources = kit.SOURCES.replace('iq:enabled "true" ; ue:crosswalk', 'iq:enabled "false" ; ue:crosswalk')
    book = build(tmp_path, monkeypatch, sources=sources, narrative="this is not turtle")
    assert list(book.rules) == [("state", kit.STATE)]
    assert [t["kind"] for t in book.rules["state", kit.STATE]["terms"]] == ["code"]
    assert book.forward == {}


def test_construction_skips_unapproved_entries_without_validating_them(tmp_path, monkeypatch):
    broken = kit.entry("draft", "draft phrase", status="candidate").replace('dcterms:creator "reviewer" ;', "")
    book = build(tmp_path, monkeypatch, narrative=kit.narrative_entries() + broken)
    assert "draft phrase" not in book.forward


def test_construction_records_disabled_code_bindings_as_unsupported(tmp_path, monkeypatch):
    sources = swapped('iq:valueKind "code" ; iq:enabled "true"', 'iq:valueKind "code" ; iq:enabled "false"')
    book = build(tmp_path, monkeypatch, sources=sources)
    assert book.unsupported == {("state", kit.STATE)}
    assert all(t["kind"] == "mention" for t in book.rules["state", kit.STATE]["terms"])


def test_construction_ignores_disabled_code_bindings_without_reviewed_links(tmp_path, monkeypatch):
    sources = swapped('iq:enabled "true" ; iq:reviewStatus', 'iq:enabled "false" ; iq:reviewStatus')
    sources = sources.replace("dcterms:references <https://example.invalid/codes/2.1> ;", "")
    book = build(tmp_path, monkeypatch, sources=sources)
    assert book.unsupported == set()


def test_construction_carries_publisher_scope_into_code_terms(tmp_path, monkeypatch):
    sources = swapped('iq:vocabularyCode "3" ;', 'iq:vocabularyCode "99" ; iq:publisherRef "XM-PUB-1" ; '
                      'iq:vocabularyURI "https://example.invalid/vocab" ; iq:vocabularyVersion "2" ; '
                      'iq:defaultVocabulary "99" ;').replace('iq:defaultVocabulary "" ;', "")
    book = build(tmp_path, monkeypatch, sources=sources)
    (term,) = [t for t in book.rules["state", kit.STATE]["terms"] if t["kind"] == "code"]
    assert (term["vocabulary"], term["default"], term["publisher"]) == ("99", "99", "XM-PUB-1")
    assert (term["vocabulary_uri"], term["version"]) == ("https://example.invalid/vocab", "2")


REGISTRY_ERRORS = [
    (("api.iatistandard.org", "api.example.invalid"), "Unsupported IATI transport endpoint"),
    (('iq:valueKind "code"', 'iq:valueKind "weird"'), "Unknown source value kind"),
    (('ue:sourceField "title"', 'ue:sourceField "sector"'), "Unsupported narrative binding"),
    (('iq:queryField "title_narrative"', 'iq:queryField "other"'), "Unsupported narrative binding"),
    (('ue:targetFile "vocabularies/states.ttl"', 'ue:targetFile "../outside.ttl"'), "Invalid vocabulary path"),
    (("dcterms:references <https://example.invalid/codes/2.1> ;",
      "dcterms:references <https://example.invalid/codes/2.1>, <https://example.invalid/codes/9> ;"),
     "Code review must scope one concept/link pair per binding"),
    (('iq:reviewStatus "approved" ;', 'iq:reviewStatus "candidate" ;'), "Unreviewed code binding"),
    (('iq:queryField "tag_code"', 'iq:queryField "other_code"'), "Unsupported coded binding"),
    (('iq:conceptPrefix "https://example.invalid/codes/"', 'iq:conceptPrefix "https://other.invalid/"'),
     "External concept has wrong vocabulary identity"),
    (('iq:conceptPrefix "https://example.invalid/codes/"', 'iq:conceptPrefix "https://example.invalid/"'),
     "Invalid scoped vocabulary code"),
    (('iq:vocabularyCode "3"', 'iq:vocabularyCode "98"'), "Publisher codes require publisher and vocabulary URI"),
]


@pytest.mark.parametrize("change,message", REGISTRY_ERRORS)
def test_construction_rejects_invalid_registry_bindings(tmp_path, monkeypatch, change, message):
    sources = swapped(*change)
    with pytest.raises(ValueError, match="^" + message + "$"):
        build(tmp_path, monkeypatch, sources=sources, narrative=kit.PREFIXES + kit.entry("one", "oral supplements"))


def test_construction_rejects_an_enabled_code_binding_without_reviewed_links(tmp_path, monkeypatch):
    sources = kit.SOURCES.replace("dcterms:references <https://example.invalid/codes/2.1> ;", "")
    with pytest.raises(ValueError, match="^Enabled code binding lacks reviewed external identities$"):
        build(tmp_path, monkeypatch, sources=sources)


def test_construction_rejects_code_targets_that_are_not_canonical_concepts(tmp_path, monkeypatch):
    states = kit.STATES.replace("a ue:State", "a ue:Other")
    with pytest.raises(ValueError, match="^Code target is not a canonical axis concept$"):
        build(tmp_path, monkeypatch, states=states, narrative=kit.PREFIXES + kit.entry("one", "oral supplements"))


def test_construction_rejects_a_missing_endpoint_declaration(tmp_path, monkeypatch):
    sources = kit.SOURCES.replace("iq:api dcat:endpointURL <https://api.iatistandard.org/datastore/activity/select> .", "")
    with pytest.raises(ValueError, match="^Expected one source/crosswalk value: http://www.w3.org/ns/dcat#endpointURL$"):
        build(tmp_path, monkeypatch, sources=sources)


def entries(*items):
    return kit.PREFIXES + "".join(items)


def broad():
    return kit.entry("b", "broad phrase", extra="; skos:broadMatch <https://example.invalid/wide> ")


NARRATIVE_ERRORS = [
    (lambda: entries(kit.entry("a", "same"), kit.entry("b", "same")), "Duplicate rawText identity"),
    (lambda: entries(kit.entry("a", " ")), "Invalid bounded phrase"),
    (lambda: entries(kit.entry("a", "x" * 121)), "Invalid bounded phrase"),
    (lambda: entries(kit.entry("a", "p").replace('dcterms:creator "reviewer" ;', "")),
     "Expected one source/crosswalk value: http://purl.org/dc/terms/creator"),
    (lambda: entries(kit.entry("a", "p").replace('dcterms:source "src" ;', "")),
     "Expected one source/crosswalk value: http://purl.org/dc/terms/source"),
    (lambda: entries(broad()), "Broad mappings are not executable"),
    (lambda: entries(kit.entry("a", "p", predicate="skos:relatedMatch")), "Approved entry lacks exact/close mapping"),
    (lambda: entries(kit.entry("a", "p", concept="https://example.invalid/other")), "Crosswalk target does not support binding axis"),
    (lambda: entries(kit.entry("a", "p", concept=kit.BASE + "states/Missing")), "Crosswalk target is not a canonical axis concept"),
    (lambda: entries(kit.entry("a", "p", concept=kit.BASE + "interventions/Missing")), "Crosswalk target is not a canonical axis concept"),
]


@pytest.mark.parametrize("make,message", NARRATIVE_ERRORS)
def test_construction_rejects_invalid_narrative_entries(tmp_path, monkeypatch, make, message):
    with pytest.raises(ValueError, match="^" + message + "$"):
        build(tmp_path, monkeypatch, narrative=make())


def test_construction_bounds_the_terms_per_concept(tmp_path, monkeypatch):
    def many(count):
        return entries(*[kit.entry(f"e{n}", f"phrase {n}") for n in range(count)])
    book = build(tmp_path, monkeypatch, narrative=many(30))
    assert len(book.rules["intervention", kit.INTERVENTION]["terms"]) == 60
    with pytest.raises(ValueError, match="^Too many bounded source terms$"):
        build(tmp_path, monkeypatch, narrative=many(31))


def test_construction_counts_code_terms_toward_the_bound(tmp_path, monkeypatch):
    def many(count):
        return entries(*[kit.entry(f"e{n}", f"phrase {n}", concept=kit.STATE) for n in range(count)])
    assert len(build(tmp_path, monkeypatch, narrative=many(29)).rules["state", kit.STATE]["terms"]) == 59
    with pytest.raises(ValueError, match="^Too many bounded source terms$"):
        build(tmp_path, monkeypatch, narrative=many(30))


def test_get_returns_a_rule_or_nothing(tmp_path, monkeypatch):
    book = build(tmp_path, monkeypatch)
    assert book.get("state", kit.STATE) is book.rules["state", kit.STATE]
    assert book.get("state", kit.INTERVENTION) is None
    assert book.get("intervention", kit.STATE) is None
    assert book.get("state", "") is None
    assert book.get("state", None) is None


def term(kind="mention", **kwargs):
    base = {"kind": "mention", "entry": "https://example.invalid/e", "binding": TITLE, "source": "title",
            "field": "title_narrative", "match": SKOS_EXACT, "phrase": "oral supplements"}
    if kind == "code":
        base = {"kind": "code", "entry": kit.CODE_URI, "binding": TAG, "source": "tag", "field": "tag_code",
                "vocabulary_field": "tag_vocabulary", "code": "2.1", "vocabulary": "3", "default": "",
                "vocabulary_uri": "", "publisher": "", "version": "", "match": SKOS_EXACT}
    return {**base, **kwargs}


@pytest.fixture
def book(tmp_path, monkeypatch):
    return build(tmp_path, monkeypatch)


def test_query_ors_narrative_phrases_in_sorted_order(book):
    rule = {"concept": kit.STATE, "terms": [term(phrase="zinc", field="title_narrative"),
                                            term(phrase="iron", field="description_narrative")]}
    assert book.query(rule) == '(description_narrative:"iron" OR title_narrative:"zinc")'


def test_query_quotes_backslashes_and_double_quotes(book):
    rule = {"concept": kit.STATE, "terms": [term(phrase='say "hi" \\ now')]}
    assert book.query(rule) == '(title_narrative:"say \\"hi\\" \\\\ now")'


def test_query_pairs_codes_with_their_vocabulary(book):
    rule = {"concept": kit.STATE, "terms": [term("code")]}
    assert book.query(rule) == '(tag_code:"2.1" AND tag_vocabulary:"3")'.join(["(", ")"])


def test_query_keeps_entries_without_a_vocabulary_when_it_is_the_default(book):
    rule = {"concept": kit.STATE, "terms": [term("code", vocabulary="1", default="1")]}
    assert book.query(rule) == ('((tag_code:"2.1" AND (tag_vocabulary:"1" OR (*:* AND -tag_vocabulary:[* TO *]))))')


def test_query_drops_duplicate_clauses(book):
    first, second = term(), term(entry="https://example.invalid/other")
    assert book.query({"concept": kit.STATE, "terms": [first, second]}) == '(title_narrative:"oral supplements")'


def raw_with(**fields):
    return {"title": [{"narrative": [{"text()": "We give oral supplements to children"}]}], **fields}


def test_support_quotes_the_matching_narrative(book):
    rule = {"concept": kit.INTERVENTION, "terms": [term()]}
    text = "We give oral supplements to children"
    assert book.support(raw_with(), rule) == [{
        "kind": "mention", "concept": kit.INTERVENTION, "crosswalk": "https://example.invalid/e", "binding": TITLE,
        "term_match": SKOS_EXACT, "path": ["title", 0, "narrative", 0, "text()"], "phrase": "oral supplements",
        "text": text, "excerpt_start": 0, "excerpt_end": len(text)}]


def test_support_windows_long_text_around_the_first_hit(book):
    text = "x " * 100 + "ORAL Supplements" + " y" * 150
    raw = {"title": [{"narrative": [{"text()": text}]}]}
    (found,) = book.support(raw, {"concept": kit.INTERVENTION, "terms": [term()]})
    assert (found["excerpt_start"], found["excerpt_end"]) == (40, 436)
    assert found["text"] == text[40:436]


def test_support_drops_a_whitespace_variant_that_the_matcher_accepts(book):
    raw = {"title": [{"narrative": [{"text()": "We give oral   supplements to children"}]}]}
    assert book.support(raw, {"concept": kit.INTERVENTION, "terms": [term()]}) == []


def test_support_ignores_missing_non_list_and_non_dict_shapes(book):
    rule = {"concept": kit.INTERVENTION, "terms": [term()]}
    assert book.support({}, rule) == []
    assert book.support({"title": "oral supplements"}, rule) == []
    assert book.support({"title": ["oral supplements", 3, None]}, rule) == []
    assert book.support({"title": [{"narrative": "oral supplements"}]}, rule) == []
    assert book.support({"title": [{"narrative": ["oral supplements", {"text()": 5}, {}]}]}, rule) == []


def test_support_requires_the_phrase_as_whole_words(book):
    rule = {"concept": kit.INTERVENTION, "terms": [term()]}
    assert book.support({"title": [{"narrative": [{"text()": "no oral supplementsX here"}]}]}, rule) == []
    assert book.support({"title": [{"narrative": [{"text()": "Xoral supplements"}]}]}, rule) == []


def test_support_reads_each_term_from_its_own_source_field(book):
    rule = {"concept": kit.INTERVENTION, "terms": [term(source="description", binding=DESCRIPTION)]}
    assert book.support(raw_with(), rule) == []
    raw = {"description": [{"narrative": [{"text()": "oral supplements"}, {"text()": "none"}, {"text()": "oral supplements"}]}]}
    assert [f["path"][3] for f in book.support(raw, rule)] == [0, 2]


def code_raw(**attrs):
    return {"tag": [{"@code": "2.1", "@vocabulary": "3", **attrs}], "reporting-org": [{"@ref": "XM-PUB-1"}, "text", {}]}


def test_support_reports_matching_codes_with_their_scope(book):
    rule = {"concept": kit.STATE, "terms": [term("code")]}
    assert book.support(code_raw(), rule) == [{
        "kind": "code", "concept": kit.STATE, "crosswalk": kit.CODE_URI, "binding": TAG, "term_match": SKOS_EXACT,
        "path": ["tag", 0], "code": "2.1", "vocabulary": "3", "vocabulary_uri": "", "publisher": "", "version": "",
        "text": "Source code 2.1 (vocabulary 3)"}]


@pytest.mark.parametrize("attrs", [{"@code": "9.9"}, {"@vocabulary": "1"}])
def test_support_rejects_wrong_codes_and_vocabularies(book, attrs):
    assert book.support(code_raw(**attrs), {"concept": kit.STATE, "terms": [term("code")]}) == []


def test_support_defaults_a_missing_vocabulary_to_the_term_default(book):
    rule = {"concept": kit.STATE, "terms": [term("code", vocabulary="1", default="1")]}
    assert len(book.support({"tag": [{"@code": "2.1"}]}, rule)) == 1
    assert book.support({"tag": [{"@code": "2.1"}]}, {"concept": kit.STATE, "terms": [term("code")]}) == []


def test_support_applies_publisher_uri_and_version_scope(book):
    scoped = term("code", publisher="XM-PUB-1", vocabulary_uri="https://example.invalid/v", version="2")
    rule = {"concept": kit.STATE, "terms": [scoped]}
    good = {"@vocabulary-uri": "https://example.invalid/v", "@vocabulary-version": "2"}
    assert len(book.support(code_raw(**good), rule)) == 1
    assert book.support(code_raw(**{**good, "@vocabulary-version": "3"}), rule) == []
    assert book.support(code_raw(**{**good, "@vocabulary-uri": "https://example.invalid/x"}), rule) == []
    other_publisher = {**code_raw(**good), "reporting-org": [{"@ref": "XM-PUB-2"}]}
    assert book.support(other_publisher, rule) == []


def test_support_returns_at_most_twelve_findings_in_term_order(book):
    narratives = [{"text()": f"oral supplements {n}"} for n in range(15)]
    found = book.support({"title": [{"narrative": narratives}]}, {"concept": kit.INTERVENTION, "terms": [term()]})
    assert [f["path"][3] for f in found] == list(range(12))
