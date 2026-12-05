"""
Task 3.7 -- API layer tests.

Uses FastAPI's TestClient (httpx-based, synchronous).
Each test function gets its own fresh in-memory SQLite database (scope="function")
so duplicate message_id collisions between tests are impossible.

Covers:
  - POST /webhook/whatsapp: 422 on malformed payload
  - POST /webhook/whatsapp: 200 on valid payload
  - GET  /webhook/whatsapp: 200 + challenge on valid verify token
  - GET  /webhook/whatsapp: 403 on invalid verify token
  - GET  /webhook/whatsapp: 403 on wrong hub.mode
"""

from __future__ import annotations

import os
import sqlite3
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "test_token_123")
os.environ.setdefault("SIE_MODE", "mock")
os.environ.setdefault("WHATSAPP_MODE", "mock")


# ---------------------------------------------------------------------------
# Test app factory -- fresh in-memory DB per call
# ---------------------------------------------------------------------------

def _make_test_app():
    """Create a FastAPI app wired to a brand-new in-memory SQLite database."""
    from fastapi import FastAPI
    from app.db.schema import create_schema
    from app.api.webhook import router as webhook_router
    from app.api.orders import router as orders_router
    from app.api.approvals import router as approvals_router

    _test_conn = sqlite3.connect(":memory:", check_same_thread=False)
    _test_conn.row_factory = sqlite3.Row
    create_schema(_test_conn)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        import app.main as main_module
        main_module._conn = _test_conn
        yield
        main_module._conn = None

    test_app = FastAPI(lifespan=lifespan)
    test_app.include_router(webhook_router)
    test_app.include_router(orders_router)
    test_app.include_router(approvals_router)
    return test_app


# scope="function": each test gets an isolated DB, no shared state
@pytest.fixture(scope="function")
def client():
    with TestClient(_make_test_app()) as c:
        yield c


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _unique_id() -> str:
    """Generate a unique message_id so tests never collide."""
    return f"wamid_{uuid.uuid4().hex[:12]}"


def _valid_payload(**overrides) -> dict:
    base = {
        "from": "+919876543210",
        "message_id": _unique_id(),
        "timestamp": 1700000000,
        "type": "text",
        "body": "Maggi 10 box chahiye",
    }
    base.update(overrides)
    return base


VERIFY_TOKEN = "test_token_123"

# All statuses the pipeline may legitimately return
VALID_PIPELINE_STATUSES = {
    "received", "draft", "clarifying", "confirmed", "pending_approval"
}


# ===========================================================================
# POST /webhook/whatsapp
# ===========================================================================

class TestWebhookPost:
    def test_valid_text_payload_returns_200(self, client: TestClient) -> None:
        resp = client.post("/webhook/whatsapp", json=_valid_payload())
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] in VALID_PIPELINE_STATUSES
        assert "trace_id" in body
        assert "reply_text" in body

    def test_missing_required_field_returns_422(self, client: TestClient) -> None:
        payload = {
            "from": "+919876543210",
            "message_id": _unique_id(),
            "timestamp": 1700000000,
            # type is missing
            "body": "some text",
        }
        resp = client.post("/webhook/whatsapp", json=payload)
        assert resp.status_code == 422

    def test_invalid_type_enum_returns_422(self, client: TestClient) -> None:
        resp = client.post(
            "/webhook/whatsapp",
            json=_valid_payload(type="video"),
        )
        assert resp.status_code == 422

    def test_missing_from_field_returns_422(self, client: TestClient) -> None:
        payload = {
            "message_id": _unique_id(),
            "timestamp": 1700000000,
            "type": "text",
            "body": "hi",
        }
        resp = client.post("/webhook/whatsapp", json=payload)
        assert resp.status_code == 422

    def test_empty_body_returns_422(self, client: TestClient) -> None:
        resp = client.post("/webhook/whatsapp", json={})
        assert resp.status_code == 422

    def test_audio_payload_without_media_ref_returns_200(self, client: TestClient) -> None:
        payload = _valid_payload(type="audio")
        resp = client.post("/webhook/whatsapp", json=payload)
        assert resp.status_code == 200

    def test_response_schema_has_required_fields(self, client: TestClient) -> None:
        resp = client.post("/webhook/whatsapp", json=_valid_payload())
        body = resp.json()
        for field_name in ("status", "trace_id", "reply_text"):
            assert field_name in body, f"Missing field: {field_name}"

    def test_duplicate_message_id_returns_200_idempotently(self, client: TestClient) -> None:
        """Redelivery of the same message_id must not crash -- returns 200 both times."""
        payload = _valid_payload(message_id="wamid_idempotent_001")
        resp1 = client.post("/webhook/whatsapp", json=payload)
        resp2 = client.post("/webhook/whatsapp", json=payload)
        assert resp1.status_code == 200
        assert resp2.status_code == 200


# ===========================================================================
# GET /webhook/whatsapp  -- verify token handshake
# ===========================================================================

class TestWebhookVerify:
    def _verify_url(self, mode: str, token: str, challenge: str) -> str:
        return (
            f"/webhook/whatsapp"
            f"?hub.mode={mode}"
            f"&hub.verify_token={token}"
            f"&hub.challenge={challenge}"
        )

    def test_valid_token_returns_200_with_challenge(self, client: TestClient) -> None:
        url = self._verify_url("subscribe", VERIFY_TOKEN, "my_challenge_xyz")
        resp = client.get(url)
        assert resp.status_code == 200
        assert resp.text == "my_challenge_xyz"

    def test_invalid_token_returns_403(self, client: TestClient) -> None:
        url = self._verify_url("subscribe", "wrong_token", "challenge_abc")
        resp = client.get(url)
        assert resp.status_code == 403

    def test_wrong_hub_mode_returns_403(self, client: TestClient) -> None:
        url = self._verify_url("unsubscribe", VERIFY_TOKEN, "challenge_def")
        resp = client.get(url)
        assert resp.status_code == 403

    def test_wrong_mode_and_wrong_token_returns_403(self, client: TestClient) -> None:
        url = self._verify_url("unsubscribe", "bad_token", "challenge_ghi")
        resp = client.get(url)
        assert resp.status_code == 403

    def test_challenge_echoed_verbatim(self, client: TestClient) -> None:
        challenge = "123abc_EXACT_MATCH"
        url = self._verify_url("subscribe", VERIFY_TOKEN, challenge)
        resp = client.get(url)
        assert resp.status_code == 200
        assert resp.text == challenge
