"""
OpenAI provider — selected with LLM_PROVIDER=openai.

Same interface as AnthropicProvider, so nothing else in the app branches on
which vendor is active.

The wrinkle worth knowing about: OpenAI's chat-completions parameters are not
uniform across models. The reasoning families (o-series, gpt-5) reject
`temperature` outright and require `max_completion_tokens` where the GPT-4
families want `max_tokens`; older models predate `json_schema` structured
outputs and only understand `json_object`. Hardcoding a model->parameters
table would be wrong the moment OpenAI ships something new, and the failure
mode is nasty — every call 400s, the composer silently falls back, and the
bot spends a whole judged test window writing template messages.

So instead this provider *learns* the model's constraints: it starts with the
richest request, and on a 400 that names a parameter, adapts and retries. The
adaptation is remembered per instance, so it costs at most a few extra calls
once at startup and nothing thereafter.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from openai import AsyncOpenAI, BadRequestError, NotFoundError, OpenAIError

from app.llm.base import LLMError, LLMProvider

logger = logging.getLogger(__name__)

# How many times we're willing to adapt-and-retry before giving up. Each
# distinct adaptation fires at most once, so this only needs to cover the
# number of quirks we know how to handle.
_MAX_ADAPTATIONS = 4

_JSON_INSTRUCTION = (
    "\n\nRespond with a single JSON object matching this schema exactly, and nothing else "
    "(no markdown fences, no commentary):\n"
)


class OpenAIProvider(LLMProvider):
    def __init__(self, api_key: str, model: str, timeout_seconds: float, effort: str | None = None) -> None:
        self._model = model
        self._effort = effort
        self._client = AsyncOpenAI(api_key=api_key, timeout=timeout_seconds)
        # Learned constraints. Start optimistic; downgrade on rejection.
        self._token_param = "max_tokens"
        self._send_temperature = True
        self._send_effort = bool(effort)
        self._structured_mode = "json_schema"  # -> "json_object" -> "prompt_only"

    @property
    def name(self) -> str:
        return f"openai:{self._model}"

    def _build_kwargs(
        self, *, system: str, user: str, json_schema: dict[str, Any], schema_name: str, max_tokens: int
    ) -> dict[str, Any]:
        user_content = user
        kwargs: dict[str, Any] = {
            "model": self._model,
            self._token_param: max_tokens,
        }

        if self._send_temperature:
            # Determinism is enforced by the composer's cache regardless, but
            # temperature=0 still reduces drift on models that accept it.
            kwargs["temperature"] = 0
        if self._send_effort and self._effort:
            kwargs["reasoning_effort"] = self._effort

        if self._structured_mode == "json_schema":
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": json_schema, "strict": True},
            }
        elif self._structured_mode == "json_object":
            kwargs["response_format"] = {"type": "json_object"}
            user_content = user + _JSON_INSTRUCTION + json.dumps(json_schema, ensure_ascii=False)
        else:  # prompt_only
            user_content = user + _JSON_INSTRUCTION + json.dumps(json_schema, ensure_ascii=False)

        kwargs["messages"] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ]
        return kwargs

    def _adapt(self, message: str) -> str | None:
        """Inspect a 400 and downgrade one constraint. Returns a description of
        what changed, or None if we don't recognise the complaint."""
        lowered = message.lower()

        if "max_completion_tokens" in lowered and self._token_param == "max_tokens":
            self._token_param = "max_completion_tokens"
            return "switched max_tokens -> max_completion_tokens"

        if "temperature" in lowered and self._send_temperature:
            self._send_temperature = False
            return "dropped temperature"

        if "reasoning_effort" in lowered and self._send_effort:
            self._send_effort = False
            return "dropped reasoning_effort"

        if ("response_format" in lowered or "json_schema" in lowered or "schema" in lowered):
            if self._structured_mode == "json_schema":
                self._structured_mode = "json_object"
                return "downgraded structured output json_schema -> json_object"
            if self._structured_mode == "json_object":
                self._structured_mode = "prompt_only"
                return "downgraded structured output json_object -> prompt-only"

        return None

    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any],
        schema_name: str,
        max_tokens: int,
    ) -> str:
        last_error: str = ""
        for _ in range(_MAX_ADAPTATIONS + 1):
            kwargs = self._build_kwargs(
                system=system, user=user, json_schema=json_schema,
                schema_name=schema_name, max_tokens=max_tokens,
            )
            try:
                response = await self._client.chat.completions.create(**kwargs)
            except BadRequestError as exc:
                last_error = str(exc)
                adaptation = self._adapt(last_error)
                if adaptation is None:
                    raise LLMError(f"openai rejected the request: {exc}") from exc
                logger.info("openai(%s): %s after 400; retrying", self._model, adaptation)
                continue
            except NotFoundError as exc:
                # Almost always a wrong/unavailable model id — worth saying so
                # plainly rather than letting it look like a transient failure.
                raise LLMError(
                    f"openai model {self._model!r} not found or not available to this key "
                    f"(set LLM_MODEL to a model your account can use): {exc}"
                ) from exc
            except OpenAIError as exc:
                raise LLMError(f"openai API error: {exc}") from exc
            except Exception as exc:  # noqa: BLE001 - network/timeout, fatal to this call
                raise LLMError(f"openai call failed: {exc}") from exc

            return self._extract_json(response)

        raise LLMError(f"openai request could not be adapted to this model: {last_error}")

    def _extract_json(self, response: Any) -> str:
        choice = response.choices[0] if response.choices else None
        text = (choice.message.content or "").strip() if choice and choice.message else ""
        if not text:
            finish = getattr(choice, "finish_reason", None) if choice else None
            raise LLMError(f"openai returned empty content (finish_reason={finish!r})")

        # In prompt-only mode the model may wrap JSON in a markdown fence.
        if text.startswith("```"):
            text = text.split("```")[1] if "```" in text[3:] else text.lstrip("`")
            if text.lstrip().lower().startswith("json"):
                text = text.lstrip()[4:]
            text = text.strip()

        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"openai returned non-JSON text: {exc}") from exc
        return text
