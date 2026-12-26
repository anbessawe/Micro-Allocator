"""
Tests for the LLM structured-extraction fail-safe contract.

``ai.extract`` talks to an OpenAI-compatible endpoint (the omlx server)
through stdlib urllib; every failure mode must return an error result —
never partial data, never a raised exception.
"""

import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

import ai.extract as extract
from pydantic import BaseModel


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _TinyDoc(BaseModel):
    """Minimal extraction schema for the fail-safe tests."""

    employer: str
    tax_year: int


def _chat_response(content: str) -> bytes:
    return json.dumps(
        {"choices": [{"message": {"role": "assistant", "content": content}}]}
    ).encode()


def _fake_urlopen(monkeypatch, content: str) -> None:
    monkeypatch.setattr(
        extract.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(_chat_response(content)),
    )


def test_extracts_validated_model_on_valid_json(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    _fake_urlopen(
        monkeypatch, '{"employer": "ACME ROBOTICS INC", "tax_year": 2025}'
    )
    result = extract.extract_structured("Extract.", _TinyDoc, timeout=1.0)
    assert result.ok
    assert result.error is None
    assert result.value == _TinyDoc(employer="ACME ROBOTICS INC", tax_year=2025)


def test_error_when_host_unconfigured(monkeypatch):
    monkeypatch.delenv("LLM_HOST", raising=False)
    result = extract.extract_structured("Extract.", _TinyDoc, timeout=1.0)
    assert not result.ok
    assert result.value is None
    assert result.error is not None
    assert "Fail-safe" in result.error


def test_error_on_malformed_json(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    _fake_urlopen(monkeypatch, "not json at all")
    result = extract.extract_structured("Extract.", _TinyDoc, timeout=1.0)
    assert not result.ok
    assert "Fail-safe" in (result.error or "")


def test_error_on_schema_mismatch(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    # Missing the required tax_year field.
    _fake_urlopen(monkeypatch, '{"employer": "ACME ROBOTICS INC"}')
    result = extract.extract_structured("Extract.", _TinyDoc, timeout=1.0)
    assert not result.ok
    assert "Fail-safe" in (result.error or "")


def test_error_on_connection_error(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")

    def _boom(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(extract.urllib.request, "urlopen", _boom)
    result = extract.extract_structured("Extract.", _TinyDoc, timeout=1.0)
    assert not result.ok
    assert "Fail-safe" in (result.error or "")


def test_payload_uses_temperature_zero_and_json_schema(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    captured = {}

    def _capture(req, timeout=None):
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        return _FakeResponse(
            _chat_response('{"employer": "ACME", "tax_year": 2024}')
        )

    monkeypatch.setattr(extract.urllib.request, "urlopen", _capture)
    result = extract.extract_structured(
        "Extract.", _TinyDoc, context="ACME W-2 2024", timeout=1.0
    )
    assert result.ok
    payload = captured["payload"]
    assert payload["temperature"] == 0.0
    assert payload["num_ctx"] == extract.NUM_CTX
    assert payload["format"] == _TinyDoc.model_json_schema()
    assert payload["messages"] == [
        {"role": "system", "content": "Extract."},
        {"role": "user", "content": "ACME W-2 2024"},
    ]


def test_truncates_context_to_budget(monkeypatch):
    """Long contexts are truncated to MAX_CONTEXT_CHARS before sending."""
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    captured = {}

    def _capture(req, timeout=None):
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        return _FakeResponse(_chat_response('{"employer": "ACME", "tax_year": 2024}'))

    monkeypatch.setattr(extract.urllib.request, "urlopen", _capture)
    result = extract.extract_structured(
        "Extract.",
        _TinyDoc,
        context="x" * (extract.MAX_CONTEXT_CHARS + 500),
        timeout=1.0,
    )
    assert result.ok
    assert (
        captured["payload"]["messages"][1]["content"]
        == "x" * extract.MAX_CONTEXT_CHARS
    )


def test_strips_markdown_fences(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    _fake_urlopen(
        monkeypatch,
        '```json\n{"employer": "ACME", "tax_year": 2023}\n```',
    )
    result = extract.extract_structured("Extract.", _TinyDoc, timeout=1.0)
    assert result.ok
    assert result.value == _TinyDoc(employer="ACME", tax_year=2023)


def test_strips_trailing_prose_after_fenced_json(monkeypatch):
    # The omlx MTP/thinking models wrap JSON in fences AND append notes
    # after the closing fence (the imports-hub bank-statement failure).
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    _fake_urlopen(
        monkeypatch,
        '```json\n{"employer": "ACME", "tax_year": 2023}\n```\n\n'
        "Notes:\n- The line items sum to 3,459.37, which with the "
        "beginning balance gives 4,659.37.\n- Braces in prose {like this} "
        'and quotes "like this" must not confuse the scanner.',
    )
    result = extract.extract_structured("Extract.", _TinyDoc, timeout=1.0)
    assert result.ok
    assert result.value == _TinyDoc(employer="ACME", tax_year=2023)


def test_first_balanced_json_handles_nested_and_escaped_values():
    # Braces/brackets inside strings (and escaped quotes) must not end the
    # value early; the first complete top-level object is returned.
    found = extract._first_balanced_json(
        'preamble {"a": {"b": "x}y\\"z"}}, trailing {"second": 1}'
    )
    assert found == '{"a": {"b": "x}y\\"z"}}'
    assert extract._first_balanced_json("no json here") is None
    assert extract._first_balanced_json('[1, 2], then {"x": 1}') == "[1, 2]"
