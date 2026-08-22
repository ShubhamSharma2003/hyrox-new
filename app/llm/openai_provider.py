"""Optional OpenAI provider — a drop-in alternative selected via LLM_PROVIDER=openai.

Kept intentionally thin: same interface as AnthropicProvider, so the rest of
the app never branches on which vendor is active. Uses Structured Outputs
(json_schema response_format) for the same reason we use output_config on
the Anthropic side — guaranteed-parseable output beats prompted JSON.
"""
from __future__ import annotations

import json
from typing import Any

from openai import AsyncOpenAI, OpenAIError

from app.llm.base import LLMError, LLMProvider


class OpenAIProvider(LLMProvider):
    def __init__(self, api_key: str, model: str, timeout_seconds: float) -> None:
        self._model = model
        self._client = AsyncOpenAI(api_key=api_key, timeout=timeout_seconds)

    @property
    def name(self) -> str:
        return f"openai:{self._model}"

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
            response = await self._client.chat.completions.create(
                model=self._model,
                temperature=0,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "schema": json_schema, "strict": True},
                },
            )
        except OpenAIError as exc:
            raise LLMError(f"openai API error: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"openai call failed: {exc}") from exc

        choice = response.choices[0] if response.choices else None
        text = choice.message.content if choice and choice.message else None
        if not text:
            raise LLMError("openai response had no content")
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"openai returned non-JSON text: {exc}") from exc
        return text
