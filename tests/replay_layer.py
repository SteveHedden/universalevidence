"""Answer outbound HTTP requests from stored files, for tests.

The API talks to the database and to the public registries through httpx and
requests. A test that wants a whole answer to be the same on every machine has
to supply both sides. This module replaces the two libraries' send step, so
every request the code under test makes is answered from a directory of stored
responses, and a request with no stored response is refused before anything is
sent and fails the test.

    @pytest.fixture
    def replayed(monkeypatch):
        with replay_layer.replaying(monkeypatch, DIRECTORY) as layer:
            yield layer

A stored response is one JSON file: the request it answers (method, address,
and a hash of the body) and the status, content type and body to give back.
Request headers are never stored, and the value of any query parameter whose
name looks like a credential is left out of the stored address.

`recording=True` is the other direction: requests go out as usual and each
answer is written to the directory. It is for a deliberate run by a person,
never for the default test run.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import requests
from requests.adapters import HTTPAdapter
from requests.structures import CaseInsensitiveDict

_CREDENTIAL_NAME = re.compile(r"key|token|secret|password|signature|auth", re.IGNORECASE)
# A paging token says which page is wanted, so it must stay part of the address.
_PAGING_NAME = re.compile(r"page|cursor|continuation", re.IGNORECASE)


def _is_credential(name: str) -> bool:
    return bool(_CREDENTIAL_NAME.search(name)) and not _PAGING_NAME.search(name)


class ReplayMiss(RuntimeError):
    """The code under test made a request that has no stored response."""


def _as_bytes(body) -> bytes:
    if body is None:
        return b""
    if isinstance(body, str):
        return body.encode("utf-8")
    return bytes(body)


def request_key(method: str, url: str, body=None) -> dict:
    """The part of a request that decides which stored response answers it."""
    parts = urlsplit(str(url))
    query = sorted(
        (name, "" if _is_credential(name) else value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
    )
    address = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, urlencode(query), ""))
    return {
        "method": method.upper(),
        "url": address,
        "body_sha256": hashlib.sha256(_as_bytes(body)).hexdigest(),
    }


def _file_name(key: dict) -> str:
    text = json.dumps(key, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20] + ".json"


def write_response(directory: Path, method: str, url: str, body, status: int,
                   content_type: str, content: bytes) -> Path:
    """Store one response. Also the way to write a made-up one by hand."""
    key = request_key(method, url, body)
    response: dict = {"status": status, "content_type": content_type}
    try:
        response["text"] = content.decode("utf-8")
    except UnicodeDecodeError:
        response["base64"] = base64.b64encode(content).decode("ascii")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / _file_name(key)
    path.write_text(
        json.dumps({"request": key, "response": response}, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


class Layer:
    """What was served, what was refused, and where the stored responses are."""

    def __init__(self, directory: Path, recording: bool = False):
        self.directory = Path(directory)
        self.recording = recording
        self.served: list[dict] = []
        self.missed: list[dict] = []
        self.written: list[Path] = []
        self._stored: dict[str, dict] = {}
        if self.directory.is_dir():
            for path in sorted(self.directory.glob("*.json")):
                entry = json.loads(path.read_text(encoding="utf-8"))
                if path.name != _file_name(entry["request"]):
                    raise ValueError(f"{path.name} is not named for the request it holds")
                self._stored[path.name] = entry["response"]

    def lookup(self, method: str, url: str, body) -> tuple[int, str, bytes]:
        key = request_key(method, url, body)
        stored = self._stored.get(_file_name(key))
        if stored is None:
            self.missed.append(key)
            raise ReplayMiss(f"no stored response for {key['method']} {key['url']}")
        self.served.append(key)
        if "text" in stored:
            content = stored["text"].encode("utf-8")
        else:
            content = base64.b64decode(stored["base64"])
        return stored["status"], stored["content_type"], content

    def store(self, method: str, url: str, body, status: int, content_type: str,
              content: bytes) -> None:
        self.written.append(
            write_response(self.directory, method, url, body, status, content_type, content)
        )
        self.served.append(request_key(method, url, body))

    def unused(self) -> list[str]:
        """Stored files no request asked for (a sign the recording has gone stale)."""
        asked = {_file_name(key) for key in self.served}
        return sorted(name for name in self._stored if name not in asked)


def _httpx_answer(request: httpx.Request, status: int, content_type: str, content: bytes):
    headers = {"content-type": content_type} if content_type else {}
    return httpx.Response(status, headers=headers, content=content, request=request)


def _requests_answer(request, status: int, content_type: str, content: bytes):
    response = requests.Response()
    response.status_code = status
    response._content = content
    response.headers = CaseInsensitiveDict({"content-type": content_type} if content_type else {})
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    response.url = request.url
    response.request = request
    return response


def install(monkeypatch, directory, recording: bool = False) -> Layer:
    """Replace the send step of httpx (both kinds of client) and of requests."""
    layer = Layer(Path(directory), recording=recording)
    real_async = httpx.AsyncHTTPTransport.handle_async_request
    real_sync = httpx.HTTPTransport.handle_request
    real_adapter = HTTPAdapter.send

    async def handle_async_request(self, request):
        body = await request.aread()
        if not layer.recording:
            return _httpx_answer(request, *layer.lookup(request.method, request.url, body))
        answer = await real_async(self, request)
        content = await answer.aread()
        await answer.aclose()
        kind = answer.headers.get("content-type", "")
        layer.store(request.method, request.url, body, answer.status_code, kind, content)
        return _httpx_answer(request, answer.status_code, kind, content)

    def handle_request(self, request):
        body = request.read()
        if not layer.recording:
            return _httpx_answer(request, *layer.lookup(request.method, request.url, body))
        answer = real_sync(self, request)
        content = answer.read()
        answer.close()
        kind = answer.headers.get("content-type", "")
        layer.store(request.method, request.url, body, answer.status_code, kind, content)
        return _httpx_answer(request, answer.status_code, kind, content)

    def send(self, request, **kwargs):
        if not layer.recording:
            return _requests_answer(request, *layer.lookup(request.method, request.url, request.body))
        answer = real_adapter(self, request, **kwargs)
        content = answer.content
        kind = answer.headers.get("content-type", "")
        layer.store(request.method, request.url, request.body, answer.status_code, kind, content)
        return _requests_answer(request, answer.status_code, kind, content)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async_request)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    monkeypatch.setattr(HTTPAdapter, "send", send)
    return layer


@contextmanager
def replaying(monkeypatch, directory, recording: bool = False):
    """Install the layer, and fail on the way out if any request was refused.

    The check on the way out matters: much of the code under test treats a
    failed upstream request as "that source is unavailable" and carries on, so
    the refusal alone would not fail the test.
    """
    layer = install(monkeypatch, directory, recording=recording)
    yield layer
    if layer.missed:
        lines = sorted({f"{key['method']} {key['url']}" for key in layer.missed})
        raise AssertionError("requests with no stored response: " + "; ".join(lines))
