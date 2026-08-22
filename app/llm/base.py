"""LLM provider interface. The composer talks to this, never to a vendor SDK directly."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class LLMError(RuntimeError):
    """Raised on any provider failure — auth, rate limit, malformed response, refusal."""


class LLMProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        ...

    @abstractmethod
    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        json_schema: dict[str, Any],
        schema_name: str,
        max_tokens: int,
    ) -> str:
        """Return raw text that is valid JSON matching json_schema.

        Implementations must raise LLMError (not a bare vendor exception) on
        any failure so the composer's fallback path can catch one thing.
        """
        ...
