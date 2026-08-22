"""
Reply-turn orchestration for POST /v1/reply.

This is where the challenge's "open challenges" (challenge-brief.md §12) are
implemented: auto-reply detection, intent-transition handling, and knowing
when to gracefully exit. The design principle is a hybrid one — a small set
of *deterministic floors* that always hold (never send a third attempt at an
auto-reply loop, never repeat a body, always end after a second hostile
message) implemented in plain code, with the LLM handling the actual
wording within whatever floor applies. Floors are cheap insurance: they
can't be prompted away by a fresh scenario the model handles badly.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from app.composer import compose_reply
from app.fallback import fallback_action_ack, fallback_apology, fallback_nudge
from app.llm.base import LLMProvider
from app.store import Conversation, ConversationStore, Turn
from app.validation import (
    contains_hostile_language,
    looks_like_canned_auto_reply,
    signals_explicit_commitment,
    signals_wants_time,
)

DEFAULT_WAIT_SECONDS = 1800
QUALIFYING_MARKERS = ["would you", "do you", "can you tell", "what if", "how about", "should i"]
ACTIONING_MARKERS = ["done", "sending", "draft", "here's", "here is", "confirm", "proceed", "next step"]


def _last_message_from_role(conv: Conversation, role: str) -> Optional[str]:
    for turn in reversed(conv.turns):
        if turn.role == role:
            return turn.body
    return None


def _is_repeat_of_last(conv: Conversation, role: str, message: str) -> bool:
    last = _last_message_from_role(conv, role)
    if last is None:
        return False
    return " ".join(last.lower().split()) == " ".join(message.lower().split())


def _looks_like_further_qualification(body: str, cta: Optional[str]) -> bool:
    lower = body.lower()
    if any(m in lower for m in ACTIONING_MARKERS):
        return False
    return cta == "open_ended" and ("?" in body or any(m in lower for m in QUALIFYING_MARKERS))


async def handle_reply(
    *,
    conversation_store: ConversationStore,
    conversation_id: str,
    merchant_id: Optional[str],
    customer_id: Optional[str],
    from_role: str,
    message: str,
    category: Optional[dict[str, Any]],
    merchant: Optional[dict[str, Any]],
    customer: Optional[dict[str, Any]],
    provider: Optional[LLMProvider],
    timeout_seconds: Optional[float] = None,
) -> dict[str, Any]:
    conv = conversation_store.get_or_create(conversation_id, merchant_id=merchant_id, customer_id=customer_id)

    # Compute repeat-detection BEFORE appending this turn — otherwise the
    # just-appended message would always match "itself". Repetition is
    # checked both within this thread and across every thread with the same
    # merchant, because an auto-responder answers each new thread identically.
    is_repeat_in_thread = _is_repeat_of_last(conv, from_role, message)
    is_repeat_for_merchant = conversation_store.note_inbound_body(merchant_id, message)
    conversation_store.append_turn(conversation_id, Turn(ts=time.time(), role=from_role, body=message))

    is_hostile = contains_hostile_language(message)
    is_canned = looks_like_canned_auto_reply(message)
    has_commitment = signals_explicit_commitment(message)
    wants_time = signals_wants_time(message)

    probable_auto_reply = is_canned or is_repeat_in_thread or is_repeat_for_merchant

    # --- Deterministic floors -------------------------------------------
    # Strikes are counted per merchant, not per conversation: the auto-responder
    # (or the annoyed human) is attached to the phone number, so a fresh
    # conversation_id must not reset our patience with them.
    auto_strikes = conv.auto_reply_strikes
    hostile_strikes = conv.hostile_strikes

    if probable_auto_reply:
        auto_strikes = conversation_store.bump_auto_reply_strikes(merchant_id) or (conv.auto_reply_strikes + 1)
        conv.auto_reply_strikes = auto_strikes
        if auto_strikes >= 2:
            decision = {
                "action": "end",
                "rationale": "Repeated canned/auto-reply pattern after one nudge attempt; exiting gracefully "
                "rather than burning further turns on a WhatsApp Business auto-responder.",
            }
            return _finalize(conversation_store, conversation_id, conv, decision, merchant_id)

    if is_hostile:
        hostile_strikes = conversation_store.bump_hostile_strikes(merchant_id) or (conv.hostile_strikes + 1)
        conv.hostile_strikes = hostile_strikes
        if hostile_strikes >= 2:
            decision = {"action": "end", "rationale": "Hostile message after an apology; ending the conversation."}
            return _finalize(conversation_store, conversation_id, conv, decision, merchant_id)

    if wants_time and not (is_hostile or has_commitment or probable_auto_reply):
        decision = {
            "action": "wait",
            "wait_seconds": DEFAULT_WAIT_SECONDS,
            "rationale": "Recipient asked for time; backing off before the next attempt.",
        }
        return _finalize(conversation_store, conversation_id, conv, decision, merchant_id)

    # --- LLM-driven path within whatever floor applies -------------------
    heuristic_flags = {
        "probable_auto_reply": probable_auto_reply,
        "auto_reply_strikes_so_far": auto_strikes,
        "hostile": is_hostile,
        "hostile_strikes_so_far": hostile_strikes,
        "explicit_commitment_detected": has_commitment,
        "bot_was_mid_pitch_or_qualifying": conv.awaiting_qualification,
    }

    conversation_turns = [{"role": t.role, "body": t.body} for t in conv.turns]
    previously_sent = [t.body for t in conv.turns if t.role == "bot"]

    decision = await compose_reply(
        category=category,
        merchant=merchant,
        customer=customer,
        conversation_turns=conversation_turns,
        latest_message=message,
        heuristic_flags=heuristic_flags,
        previously_sent_bodies=previously_sent,
        provider=provider,
        timeout_seconds=timeout_seconds,
    )

    # Deterministic floor, independent of what the LLM (or its fallback)
    # decided: challenge-brief.md Pattern B is explicit that a *first*
    # auto-reply/hostile signal gets one lightweight attempt before ending,
    # not an immediate exit. Only the second strike is allowed to end.
    if decision.get("action") == "end":
        if probable_auto_reply and auto_strikes <= 1:
            decision = fallback_nudge()
        elif is_hostile and hostile_strikes <= 1:
            decision = fallback_apology()
        elif has_commitment:
            # Never end on an explicit yes. challenge-brief.md §3/Pattern D
            # calls losing momentum after a commitment the single worst
            # failure mode, so this floor holds even when the LLM path is
            # unavailable and the generic fallback wanted to bail.
            decision = fallback_action_ack()

    return _finalize(conversation_store, conversation_id, conv, decision, merchant_id)


def _finalize(
    conversation_store: ConversationStore,
    conversation_id: str,
    conv: Conversation,
    decision: dict[str, Any],
    merchant_id: Optional[str],
) -> dict[str, Any]:
    action = decision["action"]
    if action == "send":
        body = decision["body"]
        cta = decision.get("cta", "none")
        conversation_store.append_turn(
            conversation_id, Turn(ts=time.time(), role="bot", body=body, cta=cta, action=action)
        )
        conversation_store.record_sent_body(merchant_id, body)
        conv.awaiting_qualification = _looks_like_further_qualification(body, cta)
    elif action == "end":
        conv.ended = True
        conv.awaiting_qualification = False
    elif action == "wait":
        conv.awaiting_qualification = False

    return decision
