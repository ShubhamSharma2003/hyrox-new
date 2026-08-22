"""Anthropic provider — the default composer backend.

Uses `output_config.format` (JSON-schema-constrained output) so we never have
to hand-parse free text out of the model. Determinism note: Claude 5-family
models (and 4.6+) removed `temperature`/`top_p`/`top_k` entirely, so we can't
lean on temperature=0 the way the challenge brief suggests for "older" LLMs.
Instead determinism is enforced one layer up, in app/composer.py, via a
result cache keyed by the exact input payload (see compose_cached()).
"""
from __future__ import annotations

import json
from typing import Any

import anthropic

from app.llm.base import LLMError, LLMProvider


class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str, model: str, effort: str, timeout_seconds: float) -> None:
        self._model = model
        self._effort = effort
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout_seconds)

    @property
    def name(self) -> str:
        return f"anthropic:{self._model}"

    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any],
        schema_name: str,
        max_tokens: int,
    ) -> str:
        try:
            response = await self._client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                # The system prompt (rules + rubric) is identical on every call —
                # cache it so repeated ticks/replies only pay full price once.
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                thinking={"type": "adaptive"},
                output_config={
                    "effort": self._effort,
                    "format": {"type": "json_schema", "schema": json_schema},
                },
            )
        except anthropic.APIError as exc:
            raise LLMError(f"anthropic API error: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - network/timeout/etc, all fatal to this call
            raise LLMError(f"anthropic call failed: {exc}") from exc

        if getattr(response, "stop_reason", None) == "refusal":
            raise LLMError("anthropic refused the request")

        for block in response.content:
            if getattr(block, "type", None) == "text" and block.text.strip():
                text = block.text.strip()
                try:
                    json.loads(text)
                except json.JSONDecodeError as exc:
                    raise LLMError(f"anthropic returned non-JSON text: {exc}") from exc
                return text

        raise LLMError("anthropic response had no text block")
