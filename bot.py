#!/usr/bin/env python3
"""
bot.py — the submission entry point.

The two briefs use this filename for two different things, so this module
provides both:

1. `challenge-brief.md` §7.1 asks for a `bot.py` exposing
       compose(category, merchant, trigger, customer) -> dict
   with keys body, cta, send_as, suppression_key, rationale. That is the
   `compose()` below: a plain synchronous function over plain dicts, safe to
   call from a judge's own script with no server running.

2. `challenge-testing-brief.md` §7 shows a `bot.py` that is the FastAPI app,
   run as `uvicorn bot:app --host 0.0.0.0 --port 8080`. That is the `app`
   re-exported below.

Both are thin adapters over the same implementation in app/ — there is no
second copy of the composition logic here. Running `uvicorn bot:app` and
`uvicorn app.main:app` are equivalent.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from app.composer import compose_cached
from app.derive import derive_send_as, derive_suppression_key
from app.llm.factory import build_provider

# Re-export so `uvicorn bot:app` works (challenge-testing-brief.md §7).
from app.main import app  # noqa: F401

# Built once at import. compose() is documented as usable from a bare script,
# and rebuilding an HTTP client per call would add latency to every call.
_provider = None
_provider_built = False


def _get_provider():
    global _provider, _provider_built
    if not _provider_built:
        _provider = build_provider()
        _provider_built = True
    return _provider


def compose(
    category: dict[str, Any],
    merchant: dict[str, Any],
    trigger: dict[str, Any],
    customer: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Compose the next message from the four context layers.

    Inputs are the dicts loaded straight from the dataset JSON.

    Returns a dict with:
        body            — the WhatsApp message body
        cta             — "binary_yes_stop" | "open_ended" | "none"
        send_as         — "vera" | "merchant_on_behalf"
        suppression_key — for dedup
        rationale       — why this message, what it should achieve

    Deterministic: identical inputs always produce identical output (the
    composer memoizes on a canonical hash of the four contexts — see
    app/composer.py, since current-generation models no longer expose a
    temperature to pin at 0). Completes well inside 30s: the LLM call is
    bounded by LLM_TIMEOUT_SECONDS (default 12s) and falls back to a
    deterministic, context-grounded template composer on timeout or failure,
    so this never raises and never returns an empty body.
    """
    result = asyncio.run(
        compose_cached(
            category=category,
            merchant=merchant,
            trigger=trigger,
            customer=customer,
            previously_sent_bodies=[],
            provider=_get_provider(),
        )
    )
    return {
        "body": result["body"],
        "cta": result["cta"],
        "send_as": derive_send_as(customer),
        "suppression_key": derive_suppression_key(trigger, merchant),
        "rationale": result["rationale"],
    }


if __name__ == "__main__":
    # Smoke-run compose() against the expanded dataset, if it's been generated.
    import json
    from pathlib import Path

    expanded = Path(__file__).parent / "dataset" / "expanded"
    if not expanded.exists():
        raise SystemExit(
            "Run: python3 dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded"
        )

    merchant = json.loads((expanded / "merchants" / "m_001_drmeera_dentist_delhi.json").read_text())
    category = json.loads((expanded / "categories" / f"{merchant['category_slug']}.json").read_text())
    trigger = json.loads((expanded / "triggers" / "trg_001_research_digest_dentists.json").read_text())

    print(json.dumps(compose(category, merchant, trigger, None), indent=2, ensure_ascii=False))
