"""
AI risk gate interface for the micro-allocator.

Evaluates trading decisions through an OpenAI-compatible LLM endpoint (the
omlx server, which serves Ollama-style models over ``/v1/chat/completions``).
Uses only stdlib ``urllib`` so the ``ai`` package keeps the project's
no-third-party-HTTP convention. Every failure mode (no host configured,
timeout, connection error, malformed JSON, schema mismatch, unknown decision)
defaults to VETO per the fail-safe contract.
"""

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Literal

from pydantic import BaseModel, ValidationError

#: Env var providing the OpenAI-compatible base URL, e.g.
#: ``http://100.92.57.68:11434``. The gate is disabled (fail-safe VETO) when
#: it is empty or unset.
HOST_ENV_VAR = "LLM_HOST"

#: Env var for the bearer token sent to the endpoint, when required.
API_KEY_ENV_VAR = "LLM_API_KEY"


class GateVerdict(BaseModel):
    """Represents a risk gate decision."""

    decision: Literal["APPROVE", "VETO"]
    reason: str


def _extract_content(response: Any) -> str:
    """Extract the assistant message content from an OpenAI-style response."""
    if not isinstance(response, dict):
        raise ValueError("LLM response was not a JSON object")
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("LLM response missing 'choices'")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        raise ValueError("LLM response missing message")
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("LLM response missing message content")
    return content


def _strip_fences(content: str) -> str:
    """Remove markdown code fences some models wrap JSON in."""
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1] if "\n" in text else text[3:]
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()


def _post_chat(payload: Dict[str, Any], timeout: float) -> Any:
    """POST the chat-completions payload and return the parsed JSON response."""
    host = os.getenv(HOST_ENV_VAR, "").strip().rstrip("/")
    if not host:
        raise ValueError(f"{HOST_ENV_VAR} is not configured")
    url = host + "/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv(API_KEY_ENV_VAR, "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def ask_risk_gate(
    context_type: str,
    summary: str,
    model: str = "Qwen4-35B-A3B-Uncensored-oQ4e-mtp",
    timeout: float = 60.0,
) -> GateVerdict:
    """
    Evaluate a risk decision through AI analysis.

    Args:
        context_type: Context category (e.g. "MACRO_NEWS", "SEC_10Q").
        summary: Structured summary describing the decision.
        model: Model name served by the endpoint.
        timeout: HTTP timeout in seconds.

    Returns:
        GateVerdict with decision and reasoning.

    Always defaults to VETO on any error for fail-safe operation.
    """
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

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": f"Context: {context_type}\nSummary: {summary}",
                },
            ],
            "temperature": 0.0,
            "num_ctx": 8192,
            "format": GateVerdict.model_json_schema(),
        }

        response = _post_chat(payload, timeout)
        content = _extract_content(response)

        # Validate against the exact schema; never trust unparsed model output.
        try:
            return GateVerdict.model_validate_json(_strip_fences(content))
        except ValidationError:
            return GateVerdict.model_validate(json.loads(_strip_fences(content)))

    except Exception as exc:
        return GateVerdict(
            decision="VETO",
            reason=f"Fail-safe: {type(exc).__name__} - {str(exc)}",
        )