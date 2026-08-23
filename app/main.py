"""
FastAPI wiring for the 5 endpoints the judge harness calls
(challenge-testing-brief.md §2), plus an optional teardown hook (§11).

Deterministic decisions that don't need an LLM (send_as, suppression_key,
conversation_id, template metadata) are computed here in plain code — the
composer's job is message content, not bookkeeping the harness already told
us how to do.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.composer import compose_cached
from app.config import settings
from app.conversation import handle_reply
from app.derive import derive_conversation_id, derive_send_as, derive_suppression_key, derive_template
from app.llm.base import LLMProvider
from app.llm.factory import build_provider
from app.schemas import (
    ComposedAction,
    ContextAck,
    ContextPush,
    HealthzResponse,
    MetadataResponse,
    ReplyRequest,
    ReplyResponse,
    TickRequest,
    TickResponse,
)
from app.store import PROCESS_START, Turn, context_store, conversation_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

VALID_SCOPES = {"category", "merchant", "customer", "trigger"}

_provider: Optional[LLMProvider] = None


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    global _provider
    _provider = build_provider()
    logger.info("LLM provider: %s", _provider.name if _provider else "none (fallback composer only)")
    yield


app = FastAPI(title="Vera Message Engine", version=settings.bot_version, lifespan=_lifespan)


@app.exception_handler(RequestValidationError)
async def _malformed_body(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={"accepted": False, "reason": "invalid_payload", "details": jsonable_encoder(exc.errors())},
    )


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_iso(value: str) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp and normalize to UTC-naive so callers never
    have to reason about mixed aware/naive comparisons."""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# --- Liveness / identity -----------------------------------------------

@app.get("/v1/healthz", response_model=HealthzResponse)
async def healthz() -> HealthzResponse:
    return HealthzResponse(
        status="ok",
        uptime_seconds=int(time.time() - PROCESS_START),
        contexts_loaded=context_store.counts(),
    )


@app.get("/v1/metadata", response_model=MetadataResponse)
async def metadata() -> MetadataResponse:
    return MetadataResponse(
        team_name=settings.team_name,
        team_members=settings.team_members,
        model=_provider.name if _provider else "fallback-template-composer",
        approach=settings.approach,
        contact_email=settings.contact_email,
        version=settings.bot_version,
        submitted_at=datetime.fromtimestamp(PROCESS_START, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    )


# --- Context ingestion ---------------------------------------------------

@app.post("/v1/context")
async def push_context(req: ContextPush) -> JSONResponse:
    if req.scope not in VALID_SCOPES:
        return JSONResponse(
            status_code=400,
            content={"accepted": False, "reason": "invalid_scope", "details": f"unknown scope {req.scope!r}"},
        )

    payload_size = len(json.dumps(req.payload, ensure_ascii=False).encode("utf-8"))
    if payload_size > settings.context_payload_cap_bytes:
        return JSONResponse(
            status_code=400,
            content={
                "accepted": False,
                "reason": "payload_too_large",
                "details": f"{payload_size} bytes exceeds the {settings.context_payload_cap_bytes} byte cap",
            },
        )

    accepted, reason, current_version = context_store.push(req.scope, req.context_id, req.version, req.payload)
    if accepted:
        ack = ContextAck(
            accepted=True,
            ack_id=context_store.next_ack_id(req.context_id, req.version),
            stored_at=_iso_now(),
        )
        return JSONResponse(status_code=200, content=ack.model_dump(exclude_none=True))

    status_code = 409 if reason == "stale_version" else 400
    ack = ContextAck(accepted=False, reason=reason, current_version=current_version)
    return JSONResponse(status_code=status_code, content=ack.model_dump(exclude_none=True))


# --- Tick: bot-initiated sends -------------------------------------------

def _resolve_trigger_bundle(trigger_id: str) -> Optional[tuple[dict, dict, dict, Optional[dict]]]:
    trigger = context_store.get("trigger", trigger_id)
    if not trigger:
        return None
    merchant_id = trigger.get("merchant_id")
    merchant = context_store.get("merchant", merchant_id) if merchant_id else None
    if not merchant:
        return None
    category = context_store.get("category", merchant.get("category_slug"))
    if not category:
        return None
    customer = None
    if trigger.get("scope") == "customer" and trigger.get("customer_id"):
        customer = context_store.get("customer", trigger["customer_id"])
    return trigger, merchant, category, customer


async def _compose_action_for_trigger(trigger_id: str, trigger: dict, merchant: dict, category: dict, customer: Optional[dict]) -> Optional[ComposedAction]:
    merchant_id = merchant["merchant_id"]
    conversation_id = derive_conversation_id(merchant, trigger)
    previously_sent = conversation_store.sent_bodies_for(merchant_id)

    result = await compose_cached(
        category=category,
        merchant=merchant,
        trigger=trigger,
        customer=customer,
        previously_sent_bodies=previously_sent,
        provider=_provider,
    )

    template_name, template_params = derive_template(merchant, trigger, customer)
    action = ComposedAction(
        conversation_id=conversation_id,
        merchant_id=merchant_id,
        customer_id=customer.get("customer_id") if customer else None,
        send_as=derive_send_as(customer),
        trigger_id=trigger_id,
        template_name=template_name,
        template_params=template_params,
        body=result["body"],
        cta=result["cta"],
        suppression_key=derive_suppression_key(trigger, merchant),
        rationale=result["rationale"],
    )

    conversation_store.get_or_create(conversation_id, merchant_id=merchant_id, customer_id=action.customer_id, trigger_id=trigger_id)
    conversation_store.append_turn(conversation_id, Turn(ts=time.time(), role="bot", body=action.body, cta=action.cta, action="send"))
    conversation_store.record_sent_body(merchant_id, action.body)
    conversation_store.mark_suppressed(action.suppression_key)
    return action


# exclude_none: the judge harness reads optional fields with
# `data.get("body", "")`, whose default only applies when the key is ABSENT.
# A present-but-null value returns None and crashes its `.lower()` call
# (judge_simulator.py lines 576/751/786), scoring the scenario as a failure
# even when ending the conversation was correct. Omitting nulls also matches
# the response shapes documented in challenge-testing-brief.md §2, which never
# show a null field.
@app.post("/v1/tick", response_model=TickResponse, response_model_exclude_none=True)
async def tick(req: TickRequest) -> TickResponse:
    now_dt = _parse_iso(req.now) or datetime.utcnow()

    candidates: list[tuple[str, dict, dict, dict, Optional[dict]]] = []
    for trigger_id in req.available_triggers:
        bundle = _resolve_trigger_bundle(trigger_id)
        if bundle is None:
            continue
        trigger, merchant, category, customer = bundle

        suppression_key = trigger.get("suppression_key", f"{trigger_id}:{trigger.get('merchant_id')}")
        if conversation_store.is_suppressed(suppression_key):
            continue

        expires_at = _parse_iso(trigger.get("expires_at", "")) if trigger.get("expires_at") else None
        if expires_at and expires_at < now_dt:
            continue

        candidates.append((trigger_id, trigger, merchant, category, customer))

    # Highest urgency first, so the cap below drops the least important work.
    candidates.sort(key=lambda c: -(c[1].get("urgency") or 0))

    # At most one message per merchant per tick. The FAQ technically permits
    # several (one per conversation_id), but two messages landing on the same
    # merchant's phone inside one 5-minute tick reads as spam, and the brief
    # is explicit that restraint is rewarded and spam penalized. Highest
    # urgency wins; anything dropped stays eligible on a later tick because
    # its suppression key was never marked.
    seen_merchants: set[str] = set()
    deduped = []
    for candidate in candidates:
        merchant_id = candidate[2]["merchant_id"]
        if merchant_id in seen_merchants:
            continue
        seen_merchants.add(merchant_id)
        deduped.append(candidate)
    candidates = deduped[: settings.tick_action_cap]

    if not candidates:
        return TickResponse(actions=[])

    tasks = [
        asyncio.create_task(_compose_action_for_trigger(trigger_id, trigger, merchant, category, customer))
        for (trigger_id, trigger, merchant, category, customer) in candidates
    ]
    done, pending = await asyncio.wait(tasks, timeout=settings.tick_budget_seconds)
    for t in pending:
        t.cancel()

    actions: list[ComposedAction] = []
    for t in done:
        try:
            result = t.result()
        except Exception as exc:  # noqa: BLE001 - one bad composition must not sink the whole tick
            logger.warning("tick: a trigger composition failed: %s", exc)
            continue
        if result is not None:
            actions.append(result)

    return TickResponse(actions=actions)


# --- Reply: react to a merchant/customer turn --------------------------

@app.post("/v1/reply", response_model=ReplyResponse, response_model_exclude_none=True)
async def reply(req: ReplyRequest) -> ReplyResponse:
    merchant = context_store.get("merchant", req.merchant_id) if req.merchant_id else None
    category = context_store.get("category", merchant.get("category_slug")) if merchant else None
    customer = context_store.get("customer", req.customer_id) if req.customer_id else None

    decision = await handle_reply(
        conversation_store=conversation_store,
        conversation_id=req.conversation_id,
        merchant_id=req.merchant_id,
        customer_id=req.customer_id,
        from_role=req.from_role,
        message=req.message,
        category=category,
        merchant=merchant,
        customer=customer,
        provider=_provider,
    )

    return ReplyResponse(
        action=decision["action"],
        body=decision.get("body"),
        cta=decision.get("cta"),
        wait_seconds=decision.get("wait_seconds"),
        rationale=decision["rationale"],
    )


# --- Optional teardown (challenge-testing-brief.md §11) ------------------

@app.post("/v1/teardown")
async def teardown() -> dict[str, Any]:
    context_store.clear()
    conversation_store.clear()
    return {"status": "cleared"}
