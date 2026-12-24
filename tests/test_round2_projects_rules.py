"""Direct tests for iati_live_rules.safe_url."""
import importlib

import pytest

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
rules = importlib.import_module("scripts.iati_live_rules")


@pytest.mark.parametrize("value", [
    "https://example.invalid/page",
    "http://example.invalid",
    "https://example.invalid:8443/a?b=c#d",
])
def test_safe_url_returns_http_and_https_addresses_unchanged(value):
    assert rules.safe_url(value) == value


@pytest.mark.parametrize("value", [
    "ftp://example.invalid/file",
    "javascript://example.invalid/%0Aalert(1)",
    "file:///etc/hosts",
    "HTTP-not://example.invalid",
    "//example.invalid/page",
    "example.invalid/page",
    "https://",
    "http:///path-only",
    "mailto:someone@example.invalid",
    "",
])
def test_safe_url_rejects_other_schemes_and_missing_hosts(value):
    assert rules.safe_url(value) is None


@pytest.mark.parametrize("value", [None, 5, b"https://example.invalid/", ["https://example.invalid/"], {}])
def test_safe_url_rejects_values_that_are_not_text(value):
    assert rules.safe_url(value) is None


def test_safe_url_does_not_normalise_the_text_it_returns():
    assert rules.safe_url(" https://example.invalid/") == " https://example.invalid/"
    assert rules.safe_url("HTTPS://EXAMPLE.invalid/Path") == "HTTPS://EXAMPLE.invalid/Path"
