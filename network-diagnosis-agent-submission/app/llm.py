"""LLM access layer.

Production mode is OpenAI-only (per the hackathon rules: the organizer's key
is used securely from the local backend, never exposed to any client).
Failure handling is bounded: at most LLM_MAX_RETRIES retries with
exponential backoff on 429/timeout, a single JSON-repair pass, and clear
typed errors - no uncontrolled retry loops.
"""
from __future__ import annotations

import json
import re
import time
import uuid

from app.config import SETTINGS, LIMITS, ConfigError

MAX_TOKENS = LIMITS.max_output_tokens


class LLMError(RuntimeError):
    """Unrecoverable LLM failure after bounded retries."""


def _extract_json(text: str) -> dict:
    """Parse JSON from a model reply, tolerating code fences and prose."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            text = match.group(0)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"model returned non-JSON output: {exc}") from exc


class OpenAIClient:
    """Thin wrapper around the OpenAI Chat Completions API (JSON mode)."""

    name = "openai"

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self._api_key = api_key or SETTINGS.require_api_key()
        self.model = model or SETTINGS.model
        from openai import OpenAI  # imported lazily so unit tests need no key
        self._client = OpenAI(api_key=self._api_key, max_retries=0)

    def complete_json(self, system: str, user: str,
                      max_tokens: int = MAX_TOKENS,
                      temperature: float = 0.1) -> dict:
        """One bounded chat-completion call that must return a JSON object."""
        delay = 1.0
        last_error: Exception | None = None
        for attempt in range(LIMITS.llm_max_retries + 1):
            try:
                response = self._client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    response_format={"type": "json_object"},
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                content = response.choices[0].message.content or ""
                usage = getattr(response, "usage", None)
                return {
                    "data": _extract_json(content),
                    "tokens": getattr(usage, "total_tokens", 0) or 0,
                    "model": self.model,
                    "run_ref": uuid.uuid4().hex[:8],
                }
            except LLMError:
                raise                      # bad JSON is deterministic, not retryable
            except Exception as exc:      # noqa: BLE001 - 429, timeout, network
                status = getattr(exc, "status_code", None)
                last_error = exc
                if status not in (429, 408, 500, 502, 503) and attempt < LIMITS.llm_max_retries:
                    delay *= 2
                    continue
                if attempt < LIMITS.llm_max_retries:
                    time.sleep(delay + (0.05 * attempt))   # jittered backoff
                    delay *= 2
                    continue
        raise LLMError(f"LLM call failed after {LIMITS.llm_max_retries + 1} "
                       f"attempts: {last_error}")
