"""
AI risk gate interface for the micro-allocator.

This module provides an AI-based risk gating system that evaluates
trading decisions through LLM analysis. Every failure mode (missing
dependency, timeout, connection error, malformed JSON, schema mismatch)
defaults to VETO per the fail-safe contract.
"""

import json
import os
from typing import Literal

from pydantic import BaseModel, ValidationError

try:
    import ollama

    OLLAMA_AVAILABLE = True
except ImportError:
    OLLAMA_AVAILABLE = False


class GateVerdict(BaseModel):
    """Represents a risk gate decision."""

    decision: Literal["APPROVE", "VETO"]
    reason: str


def _extract_content(response: object) -> str:
    """Extract the assistant message content from an Ollama response object."""
    message = None
    if isinstance(response, dict):
        message = response.get("message")
    else:
        message = getattr(response, "message", None)

    if message is None:
        raise ValueError("Ollama response missing 'message'")

    if isinstance(message, dict):
        content = message.get("content")
    else:
        content = getattr(message, "content", None)

    if not isinstance(content, str) or not content.strip():
        raise ValueError("Ollama response missing message content")

    return content


def ask_risk_gate(
    context_type: str,
    summary: str,
    model: str = "qwen3-coder:30b",
    timeout: float = 10.0,
) -> GateVerdict:
    """
    Evaluate a risk decision through AI analysis.

    Args:
        context_type: Context category (e.g. "MACRO_NEWS", "SEC_10Q").
        summary: Structured summary describing the decision.
        model: Ollama model name to use.
        timeout: Ollama API call timeout in seconds.

    Returns:
        GateVerdict with decision and reasoning.

    Always defaults to VETO on any error for fail-safe operation.
    """
    if not OLLAMA_AVAILABLE:
        return GateVerdict(
            decision="VETO", reason="Fail-safe: Ollama package not available"
        )

    try:
        system_prompt = f"""
        You are an AI risk analyst evaluating trading decisions.
        Evaluate the following {context_type} summary for compliance with risk guidelines.

        Guidelines:
        - Approve only when the content aligns with prudent risk management
        - Veto when content suggests excessive risk or violations of risk policies

        Respond with a JSON object containing only:
        - decision: "APPROVE" or "VETO"
        - reason: Brief explanation of your reasoning
        """

        client = ollama.Client(
            host=os.getenv("OLLAMA_HOST", "http://localhost:11434"),
            timeout=timeout,
        )

        response = client.chat(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": f"Context: {context_type}\nSummary: {summary}",
                },
            ],
            format=GateVerdict.model_json_schema(),
            options={"temperature": 0.0, "num_ctx": 8192},
        )

        content = _extract_content(response)

        # Validate against the exact schema; never trust unparsed model output.
        try:
            return GateVerdict.model_validate_json(content)
        except ValidationError:
            parsed = json.loads(content)
            return GateVerdict.model_validate(parsed)

    except Exception as exc:
        return GateVerdict(
            decision="VETO",
            reason=f"Fail-safe: {type(exc).__name__} - {str(exc)}",
        )
