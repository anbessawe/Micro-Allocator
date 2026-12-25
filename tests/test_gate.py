"""
Tests for the AI risk gate fail-safe contract.

The gate talks to an OpenAI-compatible endpoint (the omlx server) through
stdlib urllib; every failure mode must default to VETO.
"""

import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

import ai.gate as gate


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _chat_response(content: str) -> bytes:
    return json.dumps(
        {"choices": [{"message": {"role": "assistant", "content": content}}]}
    ).encode()


def test_veto_when_host_unconfigured(monkeypatch):
    monkeypatch.setattr(gate, "HOST_ENV_VAR", "LLM_HOST")
    monkeypatch.delenv("LLM_HOST", raising=False)
    verdict = gate.ask_risk_gate("SEC_10Q", "summary", timeout=1.0)
    assert verdict.decision == "VETO"
    assert "Fail-safe" in verdict.reason


def test_approve_on_valid_json(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(
            _chat_response('{"decision": "APPROVE", "reason": "ok"}')
        ),
    )
    verdict = gate.ask_risk_gate("SEC_10Q", "summary", timeout=1.0)
    assert verdict.decision == "APPROVE"
    assert verdict.reason == "ok"


def test_veto_on_malformed_response(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(_chat_response("not json")),
    )
    verdict = gate.ask_risk_gate("SEC_10Q", "summary", timeout=1.0)
    assert verdict.decision == "VETO"


def test_veto_on_connection_error(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")

    def _boom(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(gate.urllib.request, "urlopen", _boom)
    verdict = gate.ask_risk_gate("SEC_10Q", "summary", timeout=1.0)
    assert verdict.decision == "VETO"
    assert "Fail-safe" in verdict.reason


def test_veto_on_unknown_decision(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(
            _chat_response('{"decision": "MAYBE", "reason": "unsure"}')
        ),
    )
    verdict = gate.ask_risk_gate("SEC_10Q", "summary", timeout=1.0)
    assert verdict.decision == "VETO"


def test_strips_markdown_fences(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(
            _chat_response('```json\n{"decision": "APPROVE", "reason": "ok"}\n```')
        ),
    )
    verdict = gate.ask_risk_gate("SEC_10Q", "summary", timeout=1.0)
    assert verdict.decision == "APPROVE"


# ---------------------------------------------------------------------------
# ask_invest_gate (slice B, §12.7n) — same fail-safe contract
# ---------------------------------------------------------------------------


def test_invest_gate_veto_when_host_unconfigured(monkeypatch):
    monkeypatch.delenv("LLM_HOST", raising=False)
    verdict = gate.ask_invest_gate("summary", timeout=1.0)
    assert verdict.decision == "VETO"
    assert "Fail-safe" in verdict.reason
    assert verdict.suggested_amount is None


def test_invest_gate_approve_without_restatement(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(
            _chat_response('{"decision": "APPROVE", "reason": "reserve intact"}')
        ),
    )
    verdict = gate.ask_invest_gate("summary", timeout=1.0)
    assert verdict.decision == "APPROVE"
    assert verdict.suggested_amount is None


def test_invest_gate_approve_with_restatement(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(
            _chat_response(
                '{"decision": "APPROVE", "reason": "keep some back", '
                '"suggested_amount": "300.00"}'
            )
        ),
    )
    verdict = gate.ask_invest_gate("summary", timeout=1.0)
    assert verdict.decision == "APPROVE"
    assert verdict.suggested_amount == "300.00"


def test_invest_gate_veto_on_connection_error(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")

    def _boom(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(gate.urllib.request, "urlopen", _boom)
    verdict = gate.ask_invest_gate("summary", timeout=1.0)
    assert verdict.decision == "VETO"
    assert "Fail-safe" in verdict.reason

# ---------------------------------------------------------------------------
# ask_category_gate (slice §12.7yb) — same fail-safe contract
# ---------------------------------------------------------------------------


def test_category_gate_veto_when_host_unconfigured(monkeypatch):
    monkeypatch.delenv("LLM_HOST", raising=False)
    result = gate.ask_category_gate("summary", timeout=1.0)
    assert result.ok is False
    assert "Fail-safe" in (result.error or "")


def test_category_gate_accepts_the_wrapped_object(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(
            _chat_response(
                '{"suggestions": [{"pattern": "publix", "category": "Groceries",'
                ' "create_category": false, "is_income": false, "reason": "ok"}]}'
            )
        ),
    )
    result = gate.ask_category_gate("summary", timeout=1.0)
    assert result.ok is True
    assert result.error is None
    assert len(result.suggestions) == 1
    assert result.suggestions[0].pattern == "publix"


def test_category_gate_accepts_a_bare_array(monkeypatch):
    """The omlx structured-output mode may answer with the bare items array
    (the schema's ``items`` shape) instead of the wrapped object — the gate
    must still accept a valid proposal list (prod smoke test §12.7yb)."""
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(
            _chat_response(
                '[{"pattern": "publix", "category": "Groceries",'
                ' "create_category": false, "is_income": false, "reason": "ok"}]'
            )
        ),
    )
    result = gate.ask_category_gate("summary", timeout=1.0)
    assert result.ok is True
    assert len(result.suggestions) == 1
    assert result.suggestions[0].category == "Groceries"


def test_category_gate_veto_on_malformed_json(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")
    monkeypatch.setattr(
        gate.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(_chat_response("not json")),
    )
    result = gate.ask_category_gate("summary", timeout=1.0)
    assert result.ok is False
    assert "Fail-safe" in (result.error or "")


def test_category_gate_veto_on_connection_error(monkeypatch):
    monkeypatch.setenv("LLM_HOST", "http://fake:11434")

    def _boom(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(gate.urllib.request, "urlopen", _boom)
    result = gate.ask_category_gate("summary", timeout=1.0)
    assert result.ok is False
    assert "Fail-safe" in (result.error or "")


# ---------------------------------------------------------------------------
# §12.7zw — canonical items: the gate's schemas carry field descriptions
# ---------------------------------------------------------------------------


def test_gate_verdict_schema_describes_its_fields() -> None:
    """§12.7zw: GateVerdict's field descriptions document the verdict
    contract (the schema IS the prompt's format)."""
    schema = gate.GateVerdict.model_json_schema()
    properties = schema["properties"]
    assert "description" in properties["decision"]
    assert "description" in properties["reason"]
    assert "description" in properties["suggested_amount"]


def test_category_suggestion_schema_describes_its_fields() -> None:
    """§12.7zw: CategorySuggestion's field descriptions carry the proposal
    contract (pattern = substring, category = prefer existing, sign,
    reason) — the LLM reads them from ``model_json_schema()``."""
    schema = gate.CategorySuggestion.model_json_schema()
    properties = schema["properties"]
    assert "substring" in properties["pattern"]["description"].lower()
    assert "existing" in properties["category"]["description"].lower()
    assert "money in" in properties["is_income"]["description"].lower()
    assert "description" in properties["reason"]


def test_category_suggestion_result_schema_describes_its_fields() -> None:
    """§12.7zw: CategorySuggestionResult's fields document the fail-safe
    outcome (a possibly-empty proposal list or the error string)."""
    schema = gate.CategorySuggestionResult.model_json_schema()
    properties = schema["properties"]
    assert "description" in properties["suggestions"]
    assert "description" in properties["error"]
