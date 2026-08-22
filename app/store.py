"""
In-process, thread-safe state for one test run.

The testing brief is explicit that in-memory storage is fine as long as the
process doesn't restart mid-test (challenge-testing-brief.md §2.1, §12), so
we keep this deliberately simple: plain dicts behind a lock, no external
dependency to misconfigure or crash on. Two stores live here:

- ContextStore: the four context layers pushed via POST /v1/context,
  versioned and idempotent per (scope, context_id).
- ConversationStore: everything /v1/tick and /v1/reply need to remember
  across calls — turns, anti-repetition history, suppression-key dedup,
  and the small bits of per-conversation state the heuristics in
  app/conversation.py rely on (auto-reply strikes, whether the bot is
  mid-pitch, etc).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class _Entry:
    version: int
    payload: dict[str, Any]


class ContextStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], _Entry] = {}
        self._ack_seq = 0

    def push(
        self, scope: str, context_id: str, version: int, payload: dict[str, Any]
    ) -> tuple[bool, Optional[str], Optional[int]]:
        """Idempotent upsert. Returns (accepted, reason_if_rejected, current_version_if_stale)."""
        key = (scope, context_id)
        with self._lock:
            cur = self._entries.get(key)
            if cur is not None and version <= cur.version:
                if version == cur.version:
                    # Re-posting the same version is a no-op success, not a conflict.
                    return True, None, None
                return False, "stale_version", cur.version
            self._entries[key] = _Entry(version=version, payload=payload)
            return True, None, None

    def get(self, scope: str, context_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            e = self._entries.get((scope, context_id))
            return e.payload if e else None

    def get_by_slug_field(self, scope: str, field_name: str, value: str) -> Optional[dict[str, Any]]:
        """Find a context whose payload[field_name] == value (e.g. merchant by category_slug)."""
        with self._lock:
            for (s, _cid), entry in self._entries.items():
                if s == scope and entry.payload.get(field_name) == value:
                    return entry.payload
        return None

    def counts(self) -> dict[str, int]:
        counts = {"category": 0, "merchant": 0, "customer": 0, "trigger": 0}
        with self._lock:
            for (scope, _cid) in self._entries.keys():
                counts[scope] = counts.get(scope, 0) + 1
        return counts

    def all_ids(self, scope: str) -> list[str]:
        with self._lock:
            return [cid for (s, cid) in self._entries.keys() if s == scope]

    def next_ack_id(self, context_id: str, version: int) -> str:
        with self._lock:
            self._ack_seq += 1
            return f"ack_{context_id}_v{version}_{self._ack_seq}"

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


@dataclass
class Turn:
    ts: float
    role: str  # "bot" | "merchant" | "customer"
    body: str
    cta: Optional[str] = None
    action: Optional[str] = None


@dataclass
class Conversation:
    conversation_id: str
    merchant_id: Optional[str]
    customer_id: Optional[str]
    trigger_id: Optional[str]
    turns: list[Turn] = field(default_factory=list)
    auto_reply_strikes: int = 0
    hostile_strikes: int = 0
    ended: bool = False
    # True once the bot has asked a qualifying/pitch question it's waiting
    # on an answer to — cleared the moment an answer (of any kind) arrives.
    awaiting_qualification: bool = False


class ConversationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conversations: dict[str, Conversation] = {}
        # merchant_id -> set of exact bot message bodies ever sent (global,
        # cross-conversation anti-repetition per challenge-brief.md §11).
        self._sent_bodies: dict[str, set[str]] = {}
        self._suppressed: set[str] = set()
        # merchant_id -> counters that must survive across conversations.
        # A WhatsApp Business auto-responder is a property of the merchant's
        # phone number, not of one thread: the same canned text arriving in
        # three different conversations is the same auto-responder, and the
        # official judge_simulator.py's auto-reply scenario sends exactly
        # that (a fresh conversation_id per turn). Counting only per
        # conversation would let a bot nudge that auto-responder forever.
        self._merchant_auto_reply_strikes: dict[str, int] = {}
        self._merchant_hostile_strikes: dict[str, int] = {}
        # merchant_id -> normalized inbound bodies seen, for cross-conversation
        # repeat detection.
        self._inbound_bodies: dict[str, set[str]] = {}

    def get(self, conversation_id: str) -> Optional[Conversation]:
        with self._lock:
            return self._conversations.get(conversation_id)

    def get_or_create(
        self,
        conversation_id: str,
        merchant_id: Optional[str] = None,
        customer_id: Optional[str] = None,
        trigger_id: Optional[str] = None,
    ) -> Conversation:
        with self._lock:
            conv = self._conversations.get(conversation_id)
            if conv is None:
                conv = Conversation(
                    conversation_id=conversation_id,
                    merchant_id=merchant_id,
                    customer_id=customer_id,
                    trigger_id=trigger_id,
                )
                self._conversations[conversation_id] = conv
            return conv

    def append_turn(self, conversation_id: str, turn: Turn) -> None:
        with self._lock:
            conv = self._conversations.get(conversation_id)
            if conv is not None:
                conv.turns.append(turn)

    def record_sent_body(self, merchant_id: Optional[str], body: str) -> None:
        if not merchant_id:
            return
        norm = _normalize(body)
        with self._lock:
            self._sent_bodies.setdefault(merchant_id, set()).add(norm)

    def sent_bodies_for(self, merchant_id: Optional[str]) -> list[str]:
        if not merchant_id:
            return []
        with self._lock:
            return list(self._sent_bodies.get(merchant_id, set()))

    def was_body_sent(self, merchant_id: Optional[str], body: str) -> bool:
        if not merchant_id:
            return False
        norm = _normalize(body)
        with self._lock:
            return norm in self._sent_bodies.get(merchant_id, set())

    def note_inbound_body(self, merchant_id: Optional[str], body: str) -> bool:
        """Record an inbound message for this merchant. Returns True if this
        exact body was already seen from them before (in any conversation)."""
        if not merchant_id:
            return False
        norm = _normalize(body)
        with self._lock:
            seen = self._inbound_bodies.setdefault(merchant_id, set())
            already = norm in seen
            seen.add(norm)
            return already

    def seed_merchant_counters(
        self, merchant_id: Optional[str], auto_reply_strikes: int, hostile_strikes: int
    ) -> None:
        """Restore merchant-scoped counters into a fresh store. Used by callers
        that don't keep a long-lived process (see conversation_handlers.py),
        so the strike floors behave identically there and in the running bot."""
        if not merchant_id:
            return
        with self._lock:
            self._merchant_auto_reply_strikes[merchant_id] = auto_reply_strikes
            self._merchant_hostile_strikes[merchant_id] = hostile_strikes

    def bump_auto_reply_strikes(self, merchant_id: Optional[str]) -> int:
        if not merchant_id:
            return 0
        with self._lock:
            n = self._merchant_auto_reply_strikes.get(merchant_id, 0) + 1
            self._merchant_auto_reply_strikes[merchant_id] = n
            return n

    def auto_reply_strikes(self, merchant_id: Optional[str]) -> int:
        if not merchant_id:
            return 0
        with self._lock:
            return self._merchant_auto_reply_strikes.get(merchant_id, 0)

    def bump_hostile_strikes(self, merchant_id: Optional[str]) -> int:
        if not merchant_id:
            return 0
        with self._lock:
            n = self._merchant_hostile_strikes.get(merchant_id, 0) + 1
            self._merchant_hostile_strikes[merchant_id] = n
            return n

    def hostile_strikes(self, merchant_id: Optional[str]) -> int:
        if not merchant_id:
            return 0
        with self._lock:
            return self._merchant_hostile_strikes.get(merchant_id, 0)

    def mark_suppressed(self, suppression_key: str) -> None:
        with self._lock:
            self._suppressed.add(suppression_key)

    def is_suppressed(self, suppression_key: str) -> bool:
        with self._lock:
            return suppression_key in self._suppressed

    def clear(self) -> None:
        with self._lock:
            self._conversations.clear()
            self._sent_bodies.clear()
            self._suppressed.clear()
            self._merchant_auto_reply_strikes.clear()
            self._merchant_hostile_strikes.clear()
            self._inbound_bodies.clear()


def _normalize(text: str) -> str:
    return " ".join(text.strip().lower().split())


context_store = ContextStore()
conversation_store = ConversationStore()
PROCESS_START = time.time()
