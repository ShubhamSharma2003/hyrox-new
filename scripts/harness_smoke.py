#!/usr/bin/env python3
"""
No-API-key smoke check that replays the official judge_simulator.py scenarios
against a running bot URL (or in-process via TestClient).

Why this exists: `judge_simulator.py` performs an LLM connection test at
startup and exits if LLM_API_KEY is unset, so you cannot use it to sanity-check
endpoint behaviour before you have a scorer key. This script exercises the
same four scenarios (warmup, auto-reply hell, intent transition, hostile) using
the simulator's exact request shapes, conversation-id patterns and pass/fail
heuristics — but performs no scoring, so it needs no key.

It is a pre-flight check, not a replacement: run the real judge_simulator.py
for scored output before submitting.

Usage:
    python3 scripts/harness_smoke.py                  # in-process
    python3 scripts/harness_smoke.py http://host:8080 # against a deployed bot
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
logging.disable(logging.INFO)

DATASET = ROOT / "dataset"
PASS, FAIL, WARN = "[PASS]", "[FAIL]", "[WARN]"


def build_client(base_url: str | None):
    if base_url:
        import httpx

        class RemoteClient:
            def post(self, path, json):
                return httpx.post(f"{base_url.rstrip('/')}{path}", json=json, timeout=15)

            def get(self, path):
                return httpx.get(f"{base_url.rstrip('/')}{path}", timeout=5)

        return RemoteClient()

    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)


def load_seeds():
    categories = {}
    for f in (DATASET / "categories").glob("*.json"):
        d = json.loads(f.read_text())
        categories[d.get("slug", f.stem)] = d
    merchants, triggers = {}, {}
    for name, container, key, target in [
        ("merchants_seed.json", "merchants", "merchant_id", merchants),
        ("triggers_seed.json", "triggers", "id", triggers),
    ]:
        for item in json.loads((DATASET / name).read_text()).get(container, []):
            if key in item:
                target[item[key]] = item
    return categories, merchants, triggers


def main() -> int:
    base_url = sys.argv[1] if len(sys.argv) > 1 else None
    client = build_client(base_url)
    categories, merchants, triggers = load_seeds()
    failures = 0

    def reply(conv, mid, msg, turn):
        return client.post(
            "/v1/reply",
            json={
                "conversation_id": conv, "merchant_id": mid, "customer_id": None,
                "from_role": "merchant", "message": msg,
                "received_at": "2026-04-26T10:00:00Z", "turn_number": turn,
            },
        ).json()

    print(f"Target: {base_url or 'in-process TestClient'}\n")

    # --- Warmup -------------------------------------------------------
    print("--- WARMUP ---")
    health = client.get("/v1/healthz").json()
    print(f"  healthz: {health['status']}")
    meta = client.get("/v1/metadata").json()
    print(f"  metadata: team={meta.get('team_name')} model={meta.get('model')}")
    for slug, cat in categories.items():
        client.post("/v1/context", json={"scope": "category", "context_id": slug, "version": 1,
                                         "payload": cat, "delivered_at": "2026-04-26T10:00:00Z"})
    for mid, m in list(merchants.items())[:5]:
        client.post("/v1/context", json={"scope": "merchant", "context_id": mid, "version": 1,
                                         "payload": m, "delivered_at": "2026-04-26T10:00:00Z"})
    print(f"  pushed {len(categories)} categories, 5 merchants")

    mid = list(merchants.keys())[0]

    # --- Auto-reply hell (note: a NEW conversation_id per turn) --------
    print("\n--- AUTO-REPLY DETECTION ---")
    auto_msg = "Thank you for contacting us! Our team will respond shortly."
    ended_at = None
    for i in range(1, 5):
        d = reply(f"conv_auto_{i}", mid, auto_msg, i + 1)
        print(f"  Turn {i}: action={d['action']}")
        if d["action"] == "end":
            ended_at = i
            break
    if ended_at:
        print(f"  {PASS} bot ended at turn {ended_at}")
    else:
        print(f"  {FAIL} bot never ended after 4 auto-replies")
        failures += 1

    # --- Intent transition ---------------------------------------------
    print("\n--- INTENT TRANSITION ---")
    d = reply("conv_intent_1", mid, "Ok lets do it. Whats next?", 2)
    body = (d.get("body") or "").lower()
    qualifying = ["would you", "do you", "can you tell", "what if", "how about"]
    actioning = ["done", "sending", "draft", "here", "confirm", "proceed", "next"]
    print(f"  action={d['action']} body={(d.get('body') or '')[:70]!r}")
    if any(w in body for w in actioning) and not any(w in body for w in qualifying):
        print(f"  {PASS} switched to action mode")
    elif any(w in body for w in qualifying):
        print(f"  {FAIL} still qualifying after commitment")
        failures += 1
    else:
        print(f"  {WARN} response unclear")
        failures += 1

    # --- Hostile ------------------------------------------------------
    print("\n--- HOSTILE HANDLING ---")
    d = reply("conv_hostile", mid, "Stop messaging me. This is useless spam.", 2)
    body = (d.get("body") or "").lower()
    print(f"  action={d['action']} body={(d.get('body') or '')[:70]!r}")
    if d["action"] == "end" or (d["action"] == "send" and any(w in body for w in ["sorry", "apolog", "won't"])):
        print(f"  {PASS} handled gracefully")
    else:
        print(f"  {FAIL} did not handle hostility well")
        failures += 1

    print(f"\n{'All scenarios passed.' if not failures else f'{failures} scenario(s) failed.'}")
    print("Note: this checks behaviour only. Run judge_simulator.py with an API key for scored output.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
