"""Direct tests for the ISRCTN fetch entry points using a faked HTTP client."""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import sys

import httpx
import pytest

v2 = importlib.import_module("scripts.query_v2")
fi = importlib.import_module("fetch_isrctn")

ENDPOINT = "https://example.invalid/isrctn/query"


@pytest.fixture
def norm_path(tmp_path):
    path = tmp_path / "country-norm.json"
    path.write_text(json.dumps({"UK": "United Kingdom", "__comment": "skip me"}))
    return path


class FakeClient:
    def __init__(self, status=200, text="<xml/>"):
        self.status = status
        self.text = text
        self.calls = []

    async def get(self, url, params=None):
        self.calls.append((url, params))
        request = httpx.Request("GET", url, params=params)
        return httpx.Response(self.status, text=self.text, request=request)


@pytest.fixture
def parsed(monkeypatch):
    seen = []
    monkeypatch.setattr(
        fi, "parse_isrctn_xml", lambda text, norm: seen.append((text, norm)) or [{"isrctn_id": "ISRCTN99999991"}]
    )
    return seen


def run(coro):
    return asyncio.run(coro)


def test_fetch_isrctn_with_supplied_client(norm_path, parsed):
    client = FakeClient(text="<response/>")
    result = run(
        fi.fetch_isrctn(
            {"condition": "heart failure", "recruitmentCountry": ["UK", "France"]},
            client=client,
            endpoint=ENDPOINT,
            country_norm_path=norm_path,
        )
    )
    assert result == [{"isrctn_id": "ISRCTN99999991"}]
    assert client.calls == [
        (
            ENDPOINT,
            {"q": 'condition: "heart failure" AND (recruitmentCountry: UK OR recruitmentCountry: France)', "limit": "10"},
        )
    ]
    assert parsed == [("<response/>", {"UK": "United Kingdom"})]


def test_fetch_isrctn_limit_from_params_beats_default_argument(norm_path, parsed):
    client = FakeClient()
    run(fi.fetch_isrctn({"q": "free text", "limit": 25}, client=client, endpoint=ENDPOINT, country_norm_path=norm_path, limit=3))
    assert client.calls == [(ENDPOINT, {"q": "free text", "limit": "25"})]


def test_fetch_isrctn_limit_argument_used_when_params_have_none(norm_path, parsed):
    client = FakeClient()
    run(fi.fetch_isrctn({}, client=client, endpoint=ENDPOINT, country_norm_path=norm_path, limit=3))
    assert client.calls == [(ENDPOINT, {"q": "", "limit": "3"})]


@pytest.mark.parametrize("status", [429, 500, 503])
def test_fetch_isrctn_transient_errors_return_empty(norm_path, parsed, caplog, status):
    client = FakeClient(status=status)
    with caplog.at_level(logging.WARNING, logger=fi.logger.name):
        result = run(fi.fetch_isrctn({"q": "x"}, client=client, endpoint=ENDPOINT, country_norm_path=norm_path))
    assert result == []
    assert parsed == []
    assert f"ISRCTN returned {status} for params={{'q': 'x'}}; returning no results" in caplog.text


@pytest.mark.parametrize("status", [400, 404])
def test_fetch_isrctn_client_errors_propagate(norm_path, parsed, status):
    client = FakeClient(status=status)
    with pytest.raises(httpx.HTTPStatusError) as info:
        run(fi.fetch_isrctn({"q": "x"}, client=client, endpoint=ENDPOINT, country_norm_path=norm_path))
    assert info.value.response.status_code == status
    assert parsed == []


def test_fetch_isrctn_builds_its_own_client_with_30_second_timeout(monkeypatch, norm_path, parsed):
    events = []

    class OwnedClient(FakeClient):
        def __init__(self, **kwargs):
            super().__init__(text="<owned/>")
            events.append(("init", kwargs))

        async def __aenter__(self):
            events.append(("enter",))
            return self

        async def __aexit__(self, *exc):
            events.append(("exit",))

        async def get(self, url, params=None):
            events.append(("get", url, params))
            return await super().get(url, params=params)

    monkeypatch.setattr(fi.httpx, "AsyncClient", OwnedClient)
    result = run(fi.fetch_isrctn({"q": "x"}, endpoint=ENDPOINT, country_norm_path=norm_path))
    assert result == [{"isrctn_id": "ISRCTN99999991"}]
    assert events == [("init", {"timeout": 30}), ("enter",), ("get", ENDPOINT, {"q": "x", "limit": "10"}), ("exit",)]
    assert parsed == [("<owned/>", {"UK": "United Kingdom"})]


def test_async_main_passes_cli_arguments_and_prints_json(monkeypatch, capsys):
    seen = []

    async def fake_fetch(params):
        seen.append(params)
        return [{"isrctn_id": "ISRCTN99999991"}]

    monkeypatch.setattr(fi, "fetch_isrctn", fake_fetch)
    monkeypatch.setattr(
        sys, "argv", ["fetch_isrctn", "--condition", "asthma", "--recruitment-country", "UK", "--limit", "5"]
    )
    assert run(fi.async_main()) == 0
    assert seen == [
        {
            "conditionCategory": None,
            "condition": "asthma",
            "intervention": None,
            "outcomeMeasures": None,
            "recruitmentCountry": "UK",
            "limit": 5,
        }
    ]
    assert capsys.readouterr().out == json.dumps([{"isrctn_id": "ISRCTN99999991"}], indent=2) + "\n"


def test_async_main_returns_one_when_request_fails(monkeypatch, capsys, caplog):
    async def fake_fetch(params):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(fi, "fetch_isrctn", fake_fetch)
    monkeypatch.setattr(sys, "argv", ["fetch_isrctn"])
    with caplog.at_level(logging.ERROR, logger=fi.logger.name):
        assert run(fi.async_main()) == 1
    assert "ISRCTN request failed: refused" in caplog.text
    assert capsys.readouterr().out == ""


def test_main_runs_async_main_to_completion(monkeypatch, capsys):
    async def fake_fetch(params):
        return []

    monkeypatch.setattr(fi, "fetch_isrctn", fake_fetch)
    monkeypatch.setattr(sys, "argv", ["fetch_isrctn", "--intervention", "aspirin"])
    assert fi.main() == 0
    assert capsys.readouterr().out == "[]\n"
