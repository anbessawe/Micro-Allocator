"""
Tests for the AI risk gate fail-safe contract.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

import ai.gate as gate


def test_veto_when_ollama_unavailable(monkeypatch):
    monkeypatch.setattr(gate, "OLLAMA_AVAILABLE", False)
    verdict = gate.ask_risk_gate("SEC_10Q", "summary")
    assert verdict.decision == "VETO"


def test_approve_on_valid_json(monkeypatch):
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def chat(self, *args, **kwargs):
            return {"message": {"content": '{"decision": "APPROVE", "reason": "ok"}'}}

    monkeypatch.setattr(gate, "OLLAMA_AVAILABLE", True)
    monkeypatch.setattr(gate, "ollama", types.SimpleNamespace(Client=FakeClient), raising=False)

    verdict = gate.ask_risk_gate("SEC_10Q", "summary")
    assert verdict.decision == "APPROVE"


def test_veto_on_malformed_response(monkeypatch):
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def chat(self, *args, **kwargs):
            return {"message": {"content": "not json"}}

    monkeypatch.setattr(gate, "OLLAMA_AVAILABLE", True)
    monkeypatch.setattr(gate, "ollama", types.SimpleNamespace(Client=FakeClient), raising=False)

    verdict = gate.ask_risk_gate("SEC_10Q", "summary")
    assert verdict.decision == "VETO"
