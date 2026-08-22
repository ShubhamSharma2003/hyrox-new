#!/usr/bin/env python3
"""
Optional deliverable per challenge-brief.md §7.4: a standalone demonstration
of multi-turn handling, callable without the HTTP layer.

This is a thin synchronous wrapper around the exact same conversation logic
the running bot uses for POST /v1/reply (app/conversation.py — the
auto-reply/hostile/intent-transition floors and the LLM-driven reply
composer). It exists to show that logic works detached from FastAPI, against
a caller-supplied conversation state, not as a second implementation.

Example:
    from conversation_handlers import ConversationState, respond

    state = ConversationState(
        conversation_id="conv_001", merchant_id="m_001_drmeera_dentist_delhi",
        category=category_dict, merchant=merchant_dict,
    )
    decision = respond(state, "Yes, send me the abstract")
    print(decision)  # {"action": "send", "body": "...", "cta": "...", "rationale": "..."}
    # state.turns now includes both sides of the exchange for the next call.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Optional

from app.conversation import handle_reply
from app.llm.base import LLMProvider
from app.llm.factory import build_provider
from app.store import ConversationStore, Turn


@dataclass
class ConversationState:
    conversation_id: str
    merchant_id: Optional[str] = None
    customer_id: Optional[str] = None
    category: Optional[dict[str, Any]] = None
    merchant: Optional[dict[str, Any]] = None
    customer: Optional[dict[str, Any]] = None
    # Prior turns as plain dicts: {"role": "bot"|"merchant"|"customer", "body": str, "cta": str|None}
    turns: list[dict[str, Any]] = field(default_factory=list)
    # Conversation-level counters that the floors in app/conversation.py rely
    # on. Not derivable from `turns` alone, so they round-trip through state
    # explicitly — each respond() call rebuilds a throwaway ConversationStore
    # (this module makes no assumption about a long-lived process) and seeds
    # it from these before handing off to the shared handler.
    auto_reply_strikes: int = 0
    hostile_strikes: int = 0
    awaiting_qualification: bool = False


def respond(
    state: ConversationState,
    merchant_message: str,
    provider: Optional[LLMProvider] = "auto",
) -> dict[str, Any]:
    """Given the conversation so far and the latest message, produce the next
    move. Mutates state.turns in place so the caller can persist it and pass
    the same state back in on the next turn.

    provider="auto" (default) builds one from the environment on every call —
    fine for this demo module, but a real integration should build it once
    and reuse it rather than recreating an HTTP client per call.
    """
    if provider == "auto":
        provider = build_provider()

    store = ConversationStore()
    conv = store.get_or_create(state.conversation_id, merchant_id=state.merchant_id, customer_id=state.customer_id)
    for t in state.turns:
        conv.turns.append(Turn(ts=0.0, role=t["role"], body=t["body"], cta=t.get("cta")))
        if t["role"] == "bot":
            store.record_sent_body(state.merchant_id, t["body"])
    conv.auto_reply_strikes = state.auto_reply_strikes
    conv.hostile_strikes = state.hostile_strikes
    conv.awaiting_qualification = state.awaiting_qualification
    store.seed_merchant_counters(state.merchant_id, state.auto_reply_strikes, state.hostile_strikes)

    decision = asyncio.run(
        handle_reply(
            conversation_store=store,
            conversation_id=state.conversation_id,
            merchant_id=state.merchant_id,
            customer_id=state.customer_id,
            from_role="merchant" if not state.customer_id else "customer",
            message=merchant_message,
            category=state.category,
            merchant=state.merchant,
            customer=state.customer,
            provider=provider,
        )
    )

    state.turns.append({"role": "merchant" if not state.customer_id else "customer", "body": merchant_message})
    if decision.get("action") == "send":
        state.turns.append({"role": "bot", "body": decision["body"], "cta": decision.get("cta")})

    state.auto_reply_strikes = conv.auto_reply_strikes
    state.hostile_strikes = conv.hostile_strikes
    state.awaiting_qualification = conv.awaiting_qualification

    return decision


if __name__ == "__main__":
    # Tiny smoke demo using no LLM key (falls back to the deterministic
    # composer) so this file is runnable standalone with zero setup.
    demo_state = ConversationState(conversation_id="conv_demo", merchant_id="m_demo")
    print(respond(demo_state, "Thank you for contacting us! Our team will respond shortly.", provider=None))
    print(respond(demo_state, "Thank you for contacting us! Our team will respond shortly.", provider=None))
    print("Final state.turns:", demo_state.turns)
