"""
Task 4.4 -- Tests for app/agent/extract.py

Covers:
  - Property 4: intent is always a valid enum value
  - Property 5: for order intents, extraction returns schema-conforming output
  - Property 6: for non-order intents, no orders row is created
  - Language is always one of hinglish / marathi / english
  - Language is persisted to conversations.language
  - Non-order intents (price_inquiry, payment_status, complaint, other)
    produce order_data=None
"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings, strategies as st

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("SIE_MODE", "mock")

from app.db.schema import create_schema
from app.db import repositories as repo


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    create_schema(c)
    return c


def _make_conversation(conn: sqlite3.Connection, phone: str = "+919999999999") -> dict[str, Any]:
    return repo.get_or_create_conversation(conn, phone)


def _make_sie() -> Any:
    if "app.services.sie_client" in sys.modules:
        del sys.modules["app.services.sie_client"]
    from app.services.sie_client import SIEClient
    return SIEClient()


VALID_INTENTS = {"new_order", "reorder", "price_inquiry", "payment_status", "complaint", "other"}
VALID_LANGUAGES = {"hinglish", "marathi", "english"}
NON_ORDER_INTENTS = {"price_inquiry", "payment_status", "complaint", "other"}


# ===========================================================================
# 1. Property 4 -- intent is always a valid enum value
# ===========================================================================

class TestIntentEnum:
    def test_default_mock_returns_valid_intent(self, conn: sqlite3.Connection) -> None:
        from app.agent.extract import extract
        conv = _make_conversation(conn)
        result = extract("Maggi 10 box chahiye", conv["id"], conn, _make_sie())
        assert result.intent in VALID_INTENTS

    def test_invalid_intent_from_sie_coerced_to_other(
        self, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If SIE returns an unknown intent string, extract() coerces it to 'other'."""
        from app.agent import extract as extract_module
        from tests.fixtures.sie_mocks import register_mock
        import hashlib, json

        # Register a fixture that returns an invalid intent for a specific text
        text = "__invalid_intent_test__"
        payload = json.dumps({"args": [text], "kwargs": {}}, sort_keys=True)
        h = hashlib.sha256(payload.encode()).hexdigest()[:16]
        register_mock("classify_intent", h, {
            "intent": "fly_to_moon",
            "confidence": 0.99,
            "language": "english",
            "raw": {},
        })

        from app.agent.extract import extract
        conv = _make_conversation(conn, "+910001112222")
        result = extract(text, conv["id"], conn, _make_sie())
        assert result.intent == "other"


# ===========================================================================
# 2. Property 5 -- order extraction is schema-conforming
# ===========================================================================

class TestOrderExtractionSchema:
    def test_new_order_extraction_has_items(self, conn: sqlite3.Connection) -> None:
        from app.agent.extract import extract
        conv = _make_conversation(conn, "+911111111111")
        result = extract("Maggi 10 box chahiye", conv["id"], conn, _make_sie())
        # Default mock intent is new_order
        assert result.intent in {"new_order", "reorder"}
        assert result.order_data is not None
        assert isinstance(result.order_data["items"], list)

    def test_order_data_has_required_keys(self, conn: sqlite3.Connection) -> None:
        from app.agent.extract import extract
        conv = _make_conversation(conn, "+912222222222")
        result = extract("Maggi 10 box chahiye", conv["id"], conn, _make_sie())
        if result.order_data is not None:
            for key in ("buyer_id", "items", "delivery_date", "payment_mode", "notes"):
                assert key in result.order_data, f"Missing key: {key}"

    def test_items_list_elements_have_raw_name(self, conn: sqlite3.Connection) -> None:
        from app.agent.extract import extract
        conv = _make_conversation(conn, "+913333333333")
        result = extract("Maggi 10 box chahiye", conv["id"], conn, _make_sie())
        if result.order_data and result.order_data["items"]:
            for item in result.order_data["items"]:
                assert "raw_name" in item


# ===========================================================================
# 3. Property 6 -- non-order intents produce no orders row
# ===========================================================================

class TestNonOrderIntents:
    def _run_with_mocked_intent(
        self,
        conn: sqlite3.Connection,
        intent: str,
        phone: str,
    ) -> Any:
        """Register a mock for specific text and run extract."""
        import hashlib, json
        from tests.fixtures.sie_mocks import register_mock
        from app.agent.extract import extract

        text = f"__test_{intent}__"
        payload = json.dumps({"args": [text], "kwargs": {}}, sort_keys=True)
        h = hashlib.sha256(payload.encode()).hexdigest()[:16]
        register_mock("classify_intent", h, {
            "intent": intent,
            "confidence": 0.90,
            "language": "english",
            "raw": {},
        })

        conv = _make_conversation(conn, phone)
        return extract(text, conv["id"], conn, _make_sie())

    def test_price_inquiry_no_order_data(self, conn: sqlite3.Connection) -> None:
        result = self._run_with_mocked_intent(conn, "price_inquiry", "+920000000001")
        assert result.intent == "price_inquiry"
        assert result.order_data is None

    def test_payment_status_no_order_data(self, conn: sqlite3.Connection) -> None:
        result = self._run_with_mocked_intent(conn, "payment_status", "+920000000002")
        assert result.intent == "payment_status"
        assert result.order_data is None

    def test_complaint_no_order_data(self, conn: sqlite3.Connection) -> None:
        result = self._run_with_mocked_intent(conn, "complaint", "+920000000003")
        assert result.intent == "complaint"
        assert result.order_data is None

    def test_other_no_order_data(self, conn: sqlite3.Connection) -> None:
        result = self._run_with_mocked_intent(conn, "other", "+920000000004")
        assert result.intent == "other"
        assert result.order_data is None

    def test_non_order_does_not_create_orders_row(self, conn: sqlite3.Connection) -> None:
        self._run_with_mocked_intent(conn, "price_inquiry", "+920000000005")
        rows = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        assert rows == 0


# ===========================================================================
# 4. Language detection and persistence
# ===========================================================================

class TestLanguagePersistence:
    def test_language_is_valid(self, conn: sqlite3.Connection) -> None:
        from app.agent.extract import extract
        conv = _make_conversation(conn, "+930000000001")
        result = extract("Maggi 10 box", conv["id"], conn, _make_sie())
        assert result.language in VALID_LANGUAGES

    def test_language_persisted_to_conversation(self, conn: sqlite3.Connection) -> None:
        from app.agent.extract import extract
        conv = _make_conversation(conn, "+930000000002")
        result = extract("Maggi 10 box", conv["id"], conn, _make_sie())
        # Read back from DB
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT language FROM conversations WHERE id = ?", (conv["id"],)
        ).fetchone()
        assert row["language"] == result.language

    def test_invalid_language_coerced_to_hinglish(
        self, conn: sqlite3.Connection
    ) -> None:
        import hashlib, json
        from tests.fixtures.sie_mocks import register_mock
        from app.agent.extract import extract

        text = "__bad_language_test__"
        payload = json.dumps({"args": [text], "kwargs": {}}, sort_keys=True)
        h = hashlib.sha256(payload.encode()).hexdigest()[:16]
        register_mock("classify_intent", h, {
            "intent": "new_order",
            "confidence": 0.9,
            "language": "klingon",   # invalid
            "raw": {},
        })

        conv = _make_conversation(conn, "+930000000003")
        result = extract(text, conv["id"], conn, _make_sie())
        assert result.language == "hinglish"


# ===========================================================================
# 5. Hypothesis: Property 4 — intent always in valid set across all texts
# ===========================================================================

@given(text=st.text(min_size=1, max_size=300))
@settings(max_examples=50)
def test_intent_always_valid_enum(text: str) -> None:
    """
    For any input text, extract() must return an intent from VALID_INTENTS.
    The mock always returns new_order; this confirms coercion logic holds.
    """
    import sqlite3 as _sqlite3
    from app.db.schema import create_schema as _cs
    from app.db import repositories as _repo
    from app.agent.extract import extract

    c = _sqlite3.connect(":memory:")
    c.row_factory = _sqlite3.Row
    _cs(c)
    conv = _repo.get_or_create_conversation(c, "+999" + str(abs(hash(text)))[-7:])

    if "app.services.sie_client" in sys.modules:
        del sys.modules["app.services.sie_client"]
    from app.services.sie_client import SIEClient
    sie = SIEClient()

    result = extract(text, conv["id"], c, sie)
    assert result.intent in VALID_INTENTS
