"""Builds the configured LLMProvider, or None if no usable provider is configured.

Returning None (rather than raising) is deliberate: the bot must stay
operational — healthz green, tick/reply answering within budget — even if
the LLM is unreachable or unconfigured. app/composer.py treats a None
provider the same as an LLM call failure and always has the deterministic
fallback composer to fall back on (see app/fallback.py).
"""
from __future__ import annotations

import logging

from app.config import settings
from app.llm.base import LLMProvider

logger = logging.getLogger(__name__)


def build_provider() -> LLMProvider | None:
    provider = settings.llm_provider

    if provider == "none":
        return None

    if provider == "anthropic":
        if not settings.anthropic_api_key:
            logger.warning("LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is unset; using fallback composer only")
            return None
        from app.llm.anthropic_provider import AnthropicProvider

        return AnthropicProvider(
            api_key=settings.anthropic_api_key,
            model=settings.llm_model,
            effort=settings.llm_effort,
            timeout_seconds=settings.llm_timeout_seconds,
        )

    if provider == "openai":
        if not settings.openai_api_key:
            logger.warning("LLM_PROVIDER=openai but OPENAI_API_KEY is unset; using fallback composer only")
            return None
        from app.llm.openai_provider import OpenAIProvider

        return OpenAIProvider(
            api_key=settings.openai_api_key,
            model=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
            effort=settings.llm_effort,
        )

    logger.warning("Unknown LLM_PROVIDER=%r; using fallback composer only", provider)
    return None
