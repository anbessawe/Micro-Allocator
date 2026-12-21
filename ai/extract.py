"""
LLM structured-extraction interface for the micro-allocator.

Mirrors :mod:`ai.gate`: evaluates documents through an OpenAI-compatible LLM
endpoint (the omlx server, which serves Ollama-style models over
``/v1/chat/completions``) using only stdlib ``urllib``. Every failure mode
(no host configured, timeout, connection error, malformed JSON, schema
mismatch) returns a fail-safe :class:`ExtractResult` error — never partial
data, never an exception.
"""

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Generic, Optional, TypeVar

from pydantic import BaseModel

#: Env var providing the OpenAI-compatible base URL, e.g.
#: ``http://100.92.57.68:11434``. Extraction fails safe when it is empty.
HOST_ENV_VAR = "LLM_HOST"

#: Env var for the bearer token sent to the endpoint, when required.
API_KEY_ENV_VAR = "LLM_API_KEY"

#: Context window requested from the OpenAI-compatible endpoint.
NUM_CTX = 8192
#: Character budget for document context (~4 chars/token), leaving room for
#: the system prompt and JSON schema inside NUM_CTX. Longer context is
#: truncated deterministically before sending (the endpoint would otherwise
#: silently drop the tail).
MAX_CONTEXT_CHARS = 24_000

T = TypeVar("T")


@dataclass
class ExtractResult(Generic[T]):
    """Outcome of one LLM structured-extraction attempt.

    Exactly one of ``value`` / ``error`` is populated: either the fully
    schema-validated model or the fail-safe error string.
    """

    value: Optional[T]
    error: Optional[str]

    @property
    def ok(self) -> bool:
        """True when the extraction produced a validated model."""
        return self.value is not None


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
    """Normalize an LLM reply into bare JSON.

    Some models wrap the JSON in markdown code fences; the MTP/thinking
    models served by omlx additionally append explanatory prose AFTER the
    closing fence (e.g. balance-discrepancy notes). Strategy: strip the
    fences, then take the first balanced top-level JSON value (string- and
    escape-aware) so trailing prose never reaches the validator. When no
    balanced value exists the fence-stripped text is returned as-is and the
    schema validator reports the failure.
    """
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1] if "\n" in text else text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()
    extracted = _first_balanced_json(text)
    return extracted if extracted is not None else text


def _first_balanced_json(text: str) -> Optional[str]:
    """The first balanced top-level ``{...}`` or ``[...]`` value in ``text``.

    Tracks brace/bracket depth while respecting JSON strings and escape
    sequences; returns the substring of the first complete value, or None
    when the text holds no balanced value.
    """
    start: Optional[int] = None
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
            continue
        if char in "{[":
            if depth == 0:
                start = index
            depth += 1
        elif char in "}]":
            if depth > 0:
                depth -= 1
                if depth == 0 and start is not None:
                    return text[start : index + 1]
    return None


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


def extract_structured(
    prompt: str,
    schema_model: type[BaseModel],
    *,
    context: str = "",
    model: str = "Qwen4-35B-A3B-Uncensored-oQ4e-mtp",
    timeout: float = 120.0,
) -> ExtractResult[T]:
    """
    Extract one structured document from the LLM as ``schema_model`` JSON.

    Args:
        prompt: System prompt describing the extraction contract.
        schema_model: Pydantic model whose ``model_json_schema()`` constrains
            the output.
        context: Document text sent as the user message; truncated to
            MAX_CONTEXT_CHARS.
        model: Model name served by the endpoint.
        timeout: HTTP timeout in seconds.

    Returns:
        ExtractResult with the validated model, or the fail-safe error string.

    On any failure (no host, timeout, connection error, malformed JSON,
    schema-validation failure) the result carries ``error`` and ``value``
    stays None — no partial data ever.
    """
    try:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": context[:MAX_CONTEXT_CHARS]},
            ],
            "temperature": 0.0,
            "num_ctx": NUM_CTX,
            "format": schema_model.model_json_schema(),
        }
        response = _post_chat(payload, timeout)
        content = _extract_content(response)
        return ExtractResult(
            schema_model.model_validate_json(_strip_fences(content)), None
        )
    except Exception as exc:
        return ExtractResult(
            None, f"Fail-safe: {type(exc).__name__} - {exc}"
        )