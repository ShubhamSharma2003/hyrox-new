#!/usr/bin/env python3
"""
Generate submission.jsonl by running the composer offline over the 30
canonical (merchant, trigger[, customer]) test pairs, per
challenge-brief.md §6-7.

Usage:
    python3 dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded
    python3 scripts/build_submission.py

Uses whatever LLM provider is configured via the environment (LLM_PROVIDER /
ANTHROPIC_API_KEY / OPENAI_API_KEY — see app/config.py). With no key
configured it falls back to the deterministic template composer, which still
produces grounded, non-fabricated output from the real context — just
without an LLM's judgment. Set a real key and re-run for submission-quality
output.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.composer import compose_cached  # noqa: E402
from app.llm.factory import build_provider  # noqa: E402

EXPANDED_DIR = ROOT / "dataset" / "expanded"
OUTPUT_PATH = ROOT / "submission.jsonl"


def _load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_dataset() -> tuple[dict, dict, dict, dict]:
    categories = {p.stem: _load_json(p) for p in (EXPANDED_DIR / "categories").glob("*.json")}
    merchants = {p.stem: _load_json(p) for p in (EXPANDED_DIR / "merchants").glob("*.json")}
    customers = {p.stem: _load_json(p) for p in (EXPANDED_DIR / "customers").glob("*.json")}
    triggers = {p.stem: _load_json(p) for p in (EXPANDED_DIR / "triggers").glob("*.json")}
    return categories, merchants, customers, triggers


async def main() -> None:
    if not EXPANDED_DIR.exists():
        print(f"error: {EXPANDED_DIR} not found. Run dataset/generate_dataset.py first:", file=sys.stderr)
        print("  python3 dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded", file=sys.stderr)
        sys.exit(1)

    categories, merchants, customers, triggers = load_dataset()
    test_pairs = _load_json(EXPANDED_DIR / "test_pairs.json")["pairs"]
    provider = build_provider()
    print(f"Using provider: {provider.name if provider else 'none (deterministic fallback composer)'}")

    lines = []
    for pair in test_pairs:
        trigger = triggers.get(pair["trigger_id"])
        merchant = merchants.get(pair["merchant_id"])
        if trigger is None or merchant is None:
            print(f"warning: skipping {pair['test_id']} — missing trigger or merchant", file=sys.stderr)
            continue
        category = categories.get(merchant.get("category_slug"))
        customer = customers.get(pair.get("customer_id")) if pair.get("customer_id") else None

        result = await compose_cached(
            category=category,
            merchant=merchant,
            trigger=trigger,
            customer=customer,
            previously_sent_bodies=[],
            provider=provider,
        )

        send_as = "merchant_on_behalf" if customer else "vera"
        lines.append(
            {
                "test_id": pair["test_id"],
                "body": result["body"],
                "cta": result["cta"],
                "send_as": send_as,
                "suppression_key": trigger.get("suppression_key", f"{trigger['id']}:{merchant['merchant_id']}"),
                "rationale": result["rationale"],
            }
        )
        print(f"  {pair['test_id']}: {trigger['kind']} / {merchant['merchant_id']} -> {len(result['body'])} chars")

    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        for line in lines:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    print(f"Wrote {len(lines)} lines to {OUTPUT_PATH}")


if __name__ == "__main__":
    asyncio.run(main())
