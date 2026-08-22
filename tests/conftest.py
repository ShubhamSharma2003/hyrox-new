import os

# Must happen before anything imports app.config, which reads the environment
# once at module load into a frozen Settings instance.
os.environ.setdefault("LLM_PROVIDER", "none")
os.environ.setdefault("TEAM_NAME", "Test Team")
os.environ.setdefault("CONTACT_EMAIL", "test@example.com")

import pytest

from app import composer
from app.store import context_store, conversation_store


@pytest.fixture(autouse=True)
def _reset_state():
    context_store.clear()
    conversation_store.clear()
    composer._compose_cache.clear()
    yield
    context_store.clear()
    conversation_store.clear()
    composer._compose_cache.clear()


@pytest.fixture
def sample_category() -> dict:
    return {
        "slug": "dentists",
        "voice": {
            "tone": "peer_clinical",
            "vocab_allowed": ["fluoride varnish", "caries"],
            "vocab_taboo": ["guaranteed", "100% safe", "miracle"],
        },
        "offer_catalog": [{"id": "den_001", "title": "Dental Cleaning @ ₹299", "value": "299"}],
        "peer_stats": {"avg_ctr": 0.030, "avg_rating": 4.4},
        "digest": [
            {
                "id": "d_001",
                "title": "3-month recall beats 6-month",
                "source": "JIDA Oct 2026",
                "summary": "...",
            }
        ],
        "seasonal_beats": [],
        "trend_signals": [],
        "patient_content_library": [],
    }


@pytest.fixture
def sample_merchant() -> dict:
    return {
        "merchant_id": "m_001_drmeera_dentist_delhi",
        "category_slug": "dentists",
        "identity": {
            "name": "Dr. Meera's Dental Clinic",
            "owner_first_name": "Meera",
            "city": "Delhi",
            "locality": "Lajpat Nagar",
            "languages": ["en", "hi"],
        },
        "performance": {"views": 2410, "calls": 18, "ctr": 0.021},
        "offers": [{"id": "o_1", "title": "Dental Cleaning @ ₹299", "status": "active"}],
        "conversation_history": [],
        "customer_aggregate": {"total_unique_ytd": 540},
        "signals": ["ctr_below_peer_median"],
    }


@pytest.fixture
def sample_trigger() -> dict:
    return {
        "id": "trg_001_research_digest_dentists",
        "scope": "merchant",
        "kind": "research_digest",
        "source": "external",
        "merchant_id": "m_001_drmeera_dentist_delhi",
        "customer_id": None,
        "payload": {"category": "dentists", "top_item_id": "d_001"},
        "urgency": 2,
        "suppression_key": "research:dentists:2026-W17",
        "expires_at": "2026-05-03T00:00:00Z",
    }


@pytest.fixture
def sample_customer() -> dict:
    return {
        "customer_id": "c_001_priya_for_m001",
        "merchant_id": "m_001_drmeera_dentist_delhi",
        "identity": {"name": "Priya", "language_pref": "hi-en mix"},
        "relationship": {"last_visit": "2026-05-12", "visits_total": 4},
        "state": "lapsed_soft",
        "preferences": {"preferred_slots": "weekday_evening"},
        "consent": {"scope": ["recall_reminders"]},
    }
