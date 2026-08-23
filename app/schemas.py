"""
Pydantic request/response models for the 5 endpoints defined in
challenge-testing-brief.md §2. Field names and shapes mirror that document
exactly so the judge harness's JSON maps onto these without translation.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

Scope = Literal["category", "merchant", "customer", "trigger"]
CTA = Literal["binary_yes_stop", "open_ended", "none"]
SendAs = Literal["vera", "merchant_on_behalf"]
ReplyAction = Literal["send", "wait", "end"]


# --- /v1/context -----------------------------------------------------

class ContextPush(BaseModel):
    # Deliberately `str`, not the `Scope` Literal: an invalid scope must reach
    # the handler so it can return the spec's documented 400 body
    # ({"accepted": false, "reason": "invalid_scope", ...}) instead of a
    # generic pydantic validation error.
    scope: str
    context_id: str
    version: int
    payload: dict[str, Any]
    # Optional even though the brief always sends it: it is never read (the
    # store stamps its own `stored_at`), so rejecting a push for a missing
    # timestamp would forfeit a whole context for nothing.
    delivered_at: Optional[str] = None


class ContextAck(BaseModel):
    accepted: bool
    ack_id: Optional[str] = None
    stored_at: Optional[str] = None
    reason: Optional[str] = None
    current_version: Optional[int] = None
    details: Optional[str] = None


# --- /v1/tick ----------------------------------------------------------

class TickRequest(BaseModel):
    # Absent/unparseable `now` falls back to wall-clock UTC in the handler
    # rather than 400-ing the entire tick.
    now: Optional[str] = None
    available_triggers: list[str] = Field(default_factory=list)


class ComposedAction(BaseModel):
    conversation_id: str
    merchant_id: str
    customer_id: Optional[str] = None
    send_as: SendAs
    trigger_id: str
    template_name: str
    template_params: list[str] = Field(default_factory=list)
    body: str
    cta: CTA
    suppression_key: str
    rationale: str


class TickResponse(BaseModel):
    actions: list[ComposedAction] = Field(default_factory=list)


# --- /v1/reply -----------------------------------------------------

class ReplyRequest(BaseModel):
    conversation_id: str
    merchant_id: Optional[str] = None
    customer_id: Optional[str] = None
    from_role: str
    message: str
    # Neither field is read — turn position comes from the conversation store,
    # so both are tolerated as absent. The public brief's own /v1/reply example
    # (magicpin.com/vera/ai-challenge) omits `received_at`; a 400 there would
    # score as a malformed response.
    received_at: Optional[str] = None
    turn_number: Optional[int] = None


class ReplyResponse(BaseModel):
    action: ReplyAction
    body: Optional[str] = None
    cta: Optional[CTA] = None
    wait_seconds: Optional[int] = None
    rationale: str


# --- /v1/healthz & /v1/metadata -----------------------------------------

class HealthzResponse(BaseModel):
    status: Literal["ok"]
    uptime_seconds: int
    contexts_loaded: dict[str, int]


class MetadataResponse(BaseModel):
    team_name: str
    team_members: list[str]
    model: str
    approach: str
    contact_email: str
    version: str
    submitted_at: str
