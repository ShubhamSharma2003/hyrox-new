"""
The composer: turns (category, merchant, trigger, customer) — or a live
conversation turn — into a validated message, calling the LLM, validating
its output, retrying with corrective feedback on failure, and falling back
to the deterministic template composer if the LLM path can't produce a
clean result inside its time budget.

Determinism (challenge-brief.md §7.1: "must be deterministic given the same
input... set temperature=0 if using LLMs"): Claude 5-family models (and
OpenAI's newer reasoning models) don't expose temperature at all anymore, so
sampling-level determinism isn't something we can configure. Instead we
guarantee it structurally: `compose_cached` memoizes purely on the exact
JSON of the four context inputs, so calling compose() twice with byte-
identical (category, merchant, trigger, customer) always returns the
byte-identical result, regardless of what the model would have sampled the
second time.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Optional

from app.config import settings
from app.fallback import fallback_compose, fallback_reply
from app.llm.base import LLMError, LLMProvider
from app.prompts import (
    COMPOSE_SCHEMA,
    REPLY_SCHEMA,
    REPLY_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_compose_user_prompt,
    build_reply_user_prompt,
)
from app.validation import validate_compose_output, validate_reply_output

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2  # 1 initial + 1 retry with corrective feedback, sharing one time budget

_compose_cache: dict[str, dict[str, str]] = {}

# Bounds simultaneous provider calls across the whole process (see
# settings.llm_max_concurrency). Created lazily so it binds to the running
# loop rather than import-time.
_llm_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _llm_semaphore
    if _llm_semaphore is None:
        _llm_semaphore = asyncio.Semaphore(settings.llm_max_concurrency)
    return _llm_semaphore


def _canonical_hash(*parts: Any) -> str:
    blob = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


async def compose_cached(
    *,
    category: dict[str, Any],
    merchant: dict[str, Any],
    trigger: dict[str, Any],
    customer: Optional[dict[str, Any]],
    previously_sent_bodies: list[str],
    provider: Optional[LLMProvider],
    timeout_seconds: Optional[float] = None,
) -> dict[str, str]:
    """The compose(category, merchant, trigger, customer) contract from challenge-brief.md §5,
    memoized on the exact 4-context input for guaranteed determinism."""
    key = _canonical_hash(category, merchant, trigger, customer)
    cached = _compose_cache.get(key)
    if cached is not None:
        return cached

    result = await _compose_uncached(
        category=category,
        merchant=merchant,
        trigger=trigger,
        customer=customer,
        previously_sent_bodies=previously_sent_bodies,
        provider=provider,
        timeout_seconds=timeout_seconds,
    )
    _compose_cache[key] = result
    return result


async def _compose_uncached(
    *,
    category: dict[str, Any],
    merchant: dict[str, Any],
    trigger: dict[str, Any],
    customer: Optional[dict[str, Any]],
    previously_sent_bodies: list[str],
    provider: Optional[LLMProvider],
    timeout_seconds: Optional[float],
) -> dict[str, str]:
    if provider is None:
        return fallback_compose(category, merchant, trigger, customer)

    budget = timeout_seconds if timeout_seconds is not None else settings.llm_timeout_seconds

    async def _attempt_loop() -> dict[str, str]:
        user_prompt = build_compose_user_prompt(
            category=category,
            merchant=merchant,
            trigger=trigger,
            customer=customer,
            previously_sent_bodies=previously_sent_bodies,
        )
        for attempt in range(MAX_ATTEMPTS):
            try:
                async with _get_semaphore():
                    raw = await provider.complete_json(
                        system=SYSTEM_PROMPT,
                        user=user_prompt,
                        json_schema=COMPOSE_SCHEMA,
                        schema_name="compose_message",
                        max_tokens=settings.llm_max_tokens,
                    )
                data = json.loads(raw)
            except (LLMError, json.JSONDecodeError) as exc:
                logger.warning("compose LLM call failed on attempt %d: %s", attempt + 1, exc)
                break  # provider itself is unhealthy this call; retrying won't help, go to fallback

            result = validate_compose_output(
                data, category=category, previously_sent_bodies=previously_sent_bodies
            )
            if result.ok:
                return {
                    "body": data["body"].strip(),
                    "cta": data["cta"],
                    "rationale": (data.get("rationale") or "").strip()
                    or "Composed from category, merchant, and trigger context.",
                }
            logger.info("compose validation failed on attempt %d: %s", attempt + 1, result.hard_errors)
            if attempt + 1 < MAX_ATTEMPTS:
                user_prompt = user_prompt + "\n\n" + result.feedback_text()

        return fallback_compose(category, merchant, trigger, customer)

    try:
        return await asyncio.wait_for(_attempt_loop(), timeout=budget)
    except asyncio.TimeoutError:
        logger.warning("compose exceeded %.1fs budget; using deterministic fallback", budget)
        return fallback_compose(category, merchant, trigger, customer)


async def compose_reply(
    *,
    category: Optional[dict[str, Any]],
    merchant: Optional[dict[str, Any]],
    customer: Optional[dict[str, Any]],
    conversation_turns: list[dict[str, Any]],
    latest_message: str,
    heuristic_flags: dict[str, Any],
    previously_sent_bodies: list[str],
    provider: Optional[LLMProvider],
    timeout_seconds: Optional[float] = None,
) -> dict[str, Any]:
    if provider is None:
        return fallback_reply(latest_message)

    budget = timeout_seconds if timeout_seconds is not None else settings.llm_timeout_seconds

    async def _attempt_loop() -> dict[str, Any]:
        user_prompt = build_reply_user_prompt(
            category=category,
            merchant=merchant,
            customer=customer,
            conversation_turns=conversation_turns,
            latest_message=latest_message,
            heuristic_flags=heuristic_flags,
            previously_sent_bodies=previously_sent_bodies,
        )
        for attempt in range(MAX_ATTEMPTS):
            try:
                async with _get_semaphore():
                    raw = await provider.complete_json(
                        system=REPLY_SYSTEM_PROMPT,
                        user=user_prompt,
                        json_schema=REPLY_SCHEMA,
                        schema_name="reply_decision",
                        max_tokens=settings.llm_max_tokens,
                    )
                data = json.loads(raw)
            except (LLMError, json.JSONDecodeError) as exc:
                logger.warning("reply LLM call failed on attempt %d: %s", attempt + 1, exc)
                break

            result = validate_reply_output(data, previously_sent_bodies=previously_sent_bodies)
            if result.ok:
                return _normalize_reply(data)
            logger.info("reply validation failed on attempt %d: %s", attempt + 1, result.hard_errors)
            if attempt + 1 < MAX_ATTEMPTS:
                user_prompt = user_prompt + "\n\n" + result.feedback_text()

        return fallback_reply(latest_message)

    try:
        return await asyncio.wait_for(_attempt_loop(), timeout=budget)
    except asyncio.TimeoutError:
        logger.warning("reply exceeded %.1fs budget; using deterministic fallback", budget)
        return fallback_reply(latest_message)


def _normalize_reply(data: dict[str, Any]) -> dict[str, Any]:
    action = data["action"]
    out: dict[str, Any] = {
        "action": action,
        "rationale": (data.get("rationale") or "").strip() or "Decision made from conversation context.",
    }
    if action == "send":
        out["body"] = data["body"].strip()
        out["cta"] = data["cta"]
    elif action == "wait":
        wait_seconds = data.get("wait_seconds")
        out["wait_seconds"] = wait_seconds if isinstance(wait_seconds, int) and wait_seconds > 0 else 1800
    return out
