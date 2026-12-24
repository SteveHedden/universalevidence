"""Serialise values into SPARQL query text.

Every value that is not a compile-time constant must pass through one of
these functions before it is placed in query text:

* ``sparql_iri`` for IRIs (rejects; never escapes; exactly the grammar, so
  identifiers already held in the store are accepted),
* ``is_request_iri`` for IRIs taken from a request (stricter than the grammar),
* ``sparql_string`` for string literals (escapes),
* ``sparql_integer`` for numeric positions such as LIMIT and OFFSET,
* ``concept_iri`` for request-supplied taxonomy identifiers, which must
  additionally sit under the vocabulary prefix expected for their axis.

The module is imported both as ``sparql_terms`` and ``scripts.sparql_terms``.
Callers should therefore catch ``ValueError`` rather than ``SparqlTermError``
by identity.
"""

from __future__ import annotations

import unicodedata

VOCAB_PREFIX = "https://universalevidence.com/vocab/"

# Vocabulary prefixes accepted for each public query axis.
CONCEPT_AXIS_PREFIXES: dict[str, tuple[str, ...]] = {
    "state": (VOCAB_PREFIX,),
    "condition": (VOCAB_PREFIX,),
    "intervention": (f"{VOCAB_PREFIX}interventions/",),
    "outcome": (VOCAB_PREFIX,),
    "region": (f"{VOCAB_PREFIX}regions/", "https://sws.geonames.org/"),
}

IRI_SCHEMES = ("http://", "https://")

# SPARQL 1.1 grammar, production [139]:
#   IRIREF ::= '<' ([^<>"{}|^`\]-[#x00-#x20])* '>'
_IRIREF_EXCLUDED = frozenset('<>"{}|^`\\')

# Request-supplied concept identifiers are held to more than the grammar: no
# control, format or separator characters of any kind. No vocabulary identifier
# contains one. Identifiers read back from the store are held to the grammar
# only, because stored study identifiers do contain C1 control characters.
_CONCEPT_REJECTED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zs", "Zl", "Zp"})

# SPARQL 1.1 grammar, production [160]: ECHAR ::= '\' [tbnrf\"']
_ECHAR = {
    "\\": "\\\\",
    '"': '\\"',
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
    "\b": "\\b",
    "\f": "\\f",
}


class SparqlTermError(ValueError):
    """A value cannot be represented safely as the requested SPARQL term."""


def _iri_character_allowed(character: str) -> bool:
    """The IRIREF production, plus surrogates, which cannot be encoded."""
    if ord(character) <= 0x20 or character in _IRIREF_EXCLUDED:
        return False
    return not 0xD800 <= ord(character) <= 0xDFFF


def _concept_character_allowed(character: str) -> bool:
    return (
        _iri_character_allowed(character)
        and unicodedata.category(character) not in _CONCEPT_REJECTED_CATEGORIES
    )


def is_sparql_iri(value: object) -> bool:
    """Return whether ``value`` may be written verbatim between angle brackets."""
    return (
        isinstance(value, str)
        and value.startswith(IRI_SCHEMES)
        and all(_iri_character_allowed(character) for character in value)
    )


def is_request_iri(value: object) -> bool:
    """The stricter rule for an IRI taken from a request rather than the store."""
    return is_sparql_iri(value) and all(
        _concept_character_allowed(character) for character in value
    )


def sparql_iri(value: str) -> str:
    """Return ``value`` as a SPARQL IRIREF token, or raise.

    The value is never rewritten: it is accepted unchanged or rejected.
    """
    if not isinstance(value, str):
        raise SparqlTermError("Expected an IRI string")
    if not value.startswith(IRI_SCHEMES):
        raise SparqlTermError("Expected an absolute http(s) IRI")
    if not all(_iri_character_allowed(character) for character in value):
        raise SparqlTermError("IRI contains a character that is not allowed")
    return f"<{value}>"


def concept_iri(axis: str, value: str) -> str:
    """Validate a request-supplied taxonomy identifier and return it unchanged."""
    prefixes = CONCEPT_AXIS_PREFIXES.get(axis)
    if prefixes is None:
        raise SparqlTermError(f"Unknown query axis: {axis}")
    if (
        not isinstance(value, str)
        or not value.startswith("https://")
        or not value.startswith(prefixes)
    ):
        raise SparqlTermError(f"{axis} must be a canonical HTTPS taxonomy URI")
    if not all(_concept_character_allowed(character) for character in value):
        raise SparqlTermError(f"{axis} contains a character that is not allowed")
    return value


def sparql_string(value: str) -> str:
    """Return ``value`` as a double-quoted SPARQL string literal.

    Output is ASCII only. Backslash, double quote and the ECHAR controls use
    their short escapes; every other control or non-ASCII character is written
    as a ``\\uXXXX`` codepoint escape (UTF-16 code units, so characters outside
    the Basic Multilingual Plane become a surrogate pair). For well-formed
    text this is byte-for-byte what ``json.dumps`` produced here previously.
    """
    if not isinstance(value, str):
        raise SparqlTermError("Expected a string")
    parts = ['"']
    for character in value:
        escaped = _ECHAR.get(character)
        if escaped is not None:
            parts.append(escaped)
            continue
        codepoint = ord(character)
        if 0xD800 <= codepoint <= 0xDFFF:
            raise SparqlTermError("String contains an unpaired surrogate")
        if 0x20 <= codepoint < 0x7F:
            parts.append(character)
        elif codepoint <= 0xFFFF:
            parts.append(f"\\u{codepoint:04x}")
        else:
            offset = codepoint - 0x10000
            parts.append(f"\\u{0xD800 + (offset >> 10):04x}")
            parts.append(f"\\u{0xDC00 + (offset & 0x3FF):04x}")
    parts.append('"')
    return "".join(parts)


def sparql_integer(
    value: object, *, minimum: int = 0, maximum: int | None = None
) -> str:
    """Return ``value`` as a decimal integer token within the given bounds."""
    if isinstance(value, bool):
        raise SparqlTermError("Expected an integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        number = int(value)
    else:
        raise SparqlTermError("Expected an integer")
    if number < minimum or (maximum is not None and number > maximum):
        raise SparqlTermError("Integer is out of range")
    return str(number)
