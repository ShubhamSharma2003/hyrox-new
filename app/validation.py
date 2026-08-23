"""
Post-generation validation for composed messages. Anything an LLM can get
wrong that the rubric explicitly penalizes (challenge-brief.md §11, §8;
challenge-testing-brief.md §10) gets checked here before a message ever
leaves the process. Hard errors trigger a retry with corrective feedback;
if retries are exhausted, the composer falls back to the deterministic
template rather than shipping a bad message.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

ALLOWED_CTAS = {"binary_yes_stop", "open_ended", "none"}
MAX_REASONABLE_BODY_LEN = 1400

_MULTI_CTA_RE = re.compile(r"\breply\b", re.IGNORECASE)
_ENUM_OPTION_RE = re.compile(r"(?:^|\s)(?:[1-3][\).:]|reply\s+(?:yes|no|stop|\d))", re.IGNORECASE)


@dataclass
class ValidationResult:
    hard_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.hard_errors

    def feedback_text(self) -> str:
        lines = ["Your previous draft had problems — fix them and produce a new draft:"]
        lines += [f"- {e}" for e in self.hard_errors]
        lines += [f"- (minor) {w}" for w in self.warnings]
        return "\n".join(lines)


def _taboo_hits(body: str, category: dict[str, Any]) -> list[str]:
    taboos = (category.get("voice", {}) or {}).get("vocab_taboo", []) or []
    lower = body.lower()
    return [t for t in taboos if t.lower() in lower]


def validate_compose_output(
    data: dict[str, Any],
    *,
    category: dict[str, Any],
    previously_sent_bodies: list[str],
) -> ValidationResult:
    result = ValidationResult()
    body = (data.get("body") or "").strip()
    cta = data.get("cta")

    if not body:
        result.hard_errors.append("body was empty.")
        return result

    if cta not in ALLOWED_CTAS:
        result.hard_errors.append(f"cta must be one of {sorted(ALLOWED_CTAS)}, got {cta!r}.")

    norm = " ".join(body.lower().split())
    if any(norm == " ".join(prev.lower().split()) for prev in previously_sent_bodies):
        result.hard_errors.append(
            "This exact message (or a whitespace/case variant of it) was already sent to this recipient. "
            "Write a genuinely different angle."
        )

    taboo_hits = _taboo_hits(body, category)
    if taboo_hits:
        result.hard_errors.append(
            f"Body uses taboo vocabulary for this category: {taboo_hits}. Remove it."
        )

    if len(body) > MAX_REASONABLE_BODY_LEN:
        result.warnings.append(
            f"Body is {len(body)} chars — consider tightening it; WhatsApp readers skim."
        )

    reply_mentions = len(_MULTI_CTA_RE.findall(body))
    enum_options = len(_ENUM_OPTION_RE.findall(body))
    if reply_mentions >= 2 or enum_options >= 3:
        result.warnings.append(
            "Message may contain more than one competing call-to-action — keep it to a single ask "
            "(a 2-slot scheduling choice is fine, a 3-way menu is not)."
        )

    return result


def validate_reply_output(data: dict[str, Any], *, previously_sent_bodies: list[str]) -> ValidationResult:
    result = ValidationResult()
    action = data.get("action")
    if action not in {"send", "wait", "end"}:
        result.hard_errors.append(f"action must be one of send/wait/end, got {action!r}.")
        return result

    if action == "send":
        body = (data.get("body") or "").strip()
        if not body:
            result.hard_errors.append("action is 'send' but body is empty.")
            return result
        norm = " ".join(body.lower().split())
        if any(norm == " ".join(prev.lower().split()) for prev in previously_sent_bodies):
            result.hard_errors.append(
                "This exact message was already sent earlier in this conversation. Say something new."
            )
        cta = data.get("cta")
        if cta not in ALLOWED_CTAS:
            result.hard_errors.append(f"cta must be one of {sorted(ALLOWED_CTAS)} when sending, got {cta!r}.")

    if action == "wait":
        wait_seconds = data.get("wait_seconds")
        if not isinstance(wait_seconds, int) or wait_seconds <= 0:
            result.warnings.append("wait_seconds should be a positive integer; defaulting to 1800.")

    return result


def contains_hostile_language(text: str) -> bool:
    hostile_markers = [
        "stop messaging", "useless", "spam", "harass", "shut up", "go away",
        "waste of time", "annoying", "idiot", "stupid bot", "scam",
    ]
    lower = text.lower()
    return any(m in lower for m in hostile_markers)


def looks_like_canned_auto_reply(text: str) -> bool:
    canned_markers = [
        "thank you for contacting", "will get back to you", "we have received your message",
        "team will respond", "automated assistant", "automated reply", "currently unavailable",
        "hamari team tak pahuncha", "shukriya", "will revert shortly",
    ]
    lower = text.lower()
    return any(m in lower for m in canned_markers)


COMMITMENT_MARKERS = [
    "let's do it", "lets do it", "go ahead", "go for it", "sure, do it", "ok do it",
    "do it", "yes please", "haan kar do", "theek hai chalo", "confirm", "book it",
    "send it", "yes lets", "okay lets do it", "i'm in", "im in", "sounds good",
    "proceed", "please do", "why not", "let's go", "lets go",
]

# challenge-brief.md §4 names this exact phrasing as production Vera's #2
# failure mode: "When a merchant says 'I want to join,' production Vera often
# goes back to qualifying questions instead of starting the action."
JOIN_INTENT_MARKERS = [
    "want to join", "wanna join", "like to join", "interested in joining",
    "how do i join", "join karna", "join karna hai", "judna hai", "judrna hai",
    "jurna hai", "judna chahta", "sign me up", "count me in",
]

# A refusal or a deferral outranks any affirmative word in the same message.
REFUSAL_MARKERS = [
    "not interested", "no thanks", "no thank you", "don't", "dont ", "do not",
    "stop messaging", "stop sending", "unsubscribe", "remove me", "not required",
    "no need", "nahi chahiye", "mat bhejo", "nahi",
]

# Bare affirmations, and affirmations that lead into an instruction. Matched on
# the FIRST token only.
AFFIRMATIVE_OPENERS = {
    "yes", "yeah", "yep", "yup", "ya", "ok", "okay", "sure", "haan", "han", "ji",
    "theek", "thik", "bilkul", "absolutely", "definitely", "confirmed", "done",
}

# Imperative instructions carrying no affirmative word ("send it", "bhej do").
# Also matched on the first token only: substring matching turned "what do you
# mean" and "starting price?" into commitments.
ACTION_VERBS = {
    "send", "start", "draft", "book", "proceed", "share", "schedule", "begin",
    "setup", "bhej", "bhejo", "karo", "chalo", "shuru",
}

_TOKEN_RE = re.compile(r"[^a-z0-9'\s]+")


def _lead_tokens(text: str) -> list[str]:
    return _TOKEN_RE.sub(" ", text.lower()).split()[:2]


def signals_explicit_commitment(text: str) -> bool:
    """Detect that the recipient has said go.

    Deliberately broader than a phrase list: the old substring-only version
    missed the brief's own canonical accept ("Yes, send me the abstract"), a
    bare "yes", every Hindi accept, and "I want to join" — so the
    never-end-on-a-yes floor in app.conversation was unreachable for the most
    common ways a merchant actually agrees.
    """
    lower = text.lower()

    # "ok, call you back tomorrow" is a deferral, not a go-ahead: it must keep
    # reaching the wait floor rather than triggering an action acknowledgement.
    if any(m in lower for m in REFUSAL_MARKERS) or signals_wants_time(text):
        return False

    if any(m in lower for m in COMMITMENT_MARKERS):
        return True
    if any(m in lower for m in JOIN_INTENT_MARKERS):
        return True

    lead = _lead_tokens(text)
    if not lead:
        return False
    # Affirmation must lead ("yes ...") — checking deeper would match "is that
    # a yes". An imperative verb may sit one token in, so that a Hindi accept
    # like "ha bhejo" is not missed.
    return lead[0] in AFFIRMATIVE_OPENERS or any(t in ACTION_VERBS for t in lead)


WAIT_MARKERS = ["call you back", "not now", "busy right now", "later today", "will check and reply", "give me time"]


def signals_wants_time(text: str) -> bool:
    lower = text.lower()
    return any(m in lower for m in WAIT_MARKERS)
