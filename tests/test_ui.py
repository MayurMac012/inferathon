"""
Task 10 -- Tests for the Simulator UI routes.

Uses FastAPI TestClient with in-memory SQLite (function scope).
Verifies:
  - GET / returns 200 with expected HTML structure
  - GET / contains HTMX attributes and key UI elements
  - POST /ui/send returns 200 with chat bubble HTML
  - GET /ui/approvals returns 200
  - GET /ui/trace/{id} returns 200 for existing trace, 404 for missing
  - GET /ui/orders/{id} returns 200 for existing order, 404 for missing
  - JSON API endpoints (POST /webhook/whatsapp, GET /orders, GET /approvals)
    still return JSON with correct Content-Type (not HTML)
"""

from __future__ import annotations

import json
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

os.environ.setdefault("SIE_MODE", "mock")
os.environ.setdefault("WHATSAPP_MODE", "mock")
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "test_token_123")

from app.db.schema import create_schema
from app.db import repositories as repo


# ---------------------------------------------------------------------------
# Test app factory
# ---------------------------------------------------------------------------

def _make_test_app():
    from fastapi import FastAPI
    from app.api.webhook import router as webhook_router
    from app.api.orders import router as orders_router
    from app.api.approvals import router as approvals_router
    from app.api.ui import router as ui_router

    _conn = sqlite3.connect(":memory:", check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    create_schema(_conn)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        import app.main as m
        m._conn = _conn
        yield
        m._conn = None

    application = FastAPI(lifespan=lifespan)
    application.include_router(webhook_router)
    application.include_router(orders_router)
    application.include_router(approvals_router)
    application.include_router(ui_router)
    return application, _conn


@pytest.fixture(scope="function")
def app_conn():
    return _make_test_app()


@pytest.fixture(scope="function")
def client(app_conn):
    app, conn = app_conn
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="function")
def conn(app_conn):
    _, c = app_conn
    return c


def _unique_id():
    return f"wamid_{uuid.uuid4().hex[:12]}"


# ===========================================================================
# 1. GET / — main page
# ===========================================================================

class TestIndexPage:
    def test_returns_200(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_content_type_is_html(self, client):
        resp = client.get("/")
        assert "text/html" in resp.headers.get("content-type", "")

    def test_contains_htmx_script(self, client):
        resp = client.get("/")
        assert "htmx" in resp.text.lower()

    def test_contains_send_form(self, client):
        resp = client.get("/")
        assert 'hx-post="/ui/send"' in resp.text

    def test_contains_approvals_tab(self, client):
        resp = client.get("/")
        assert "Approvals" in resp.text or "approvals" in resp.text

    def test_contains_chat_thread(self, client):
        resp = client.get("/")
        assert "chat-thread" in resp.text

    def test_contains_trace_panel(self, client):
        resp = client.get("/")
        assert "trace-panel" in resp.text or "Reasoning Trace" in resp.text

    def test_contains_buyer_select(self, client):
        resp = client.get("/")
        assert "buyer-select" in resp.text


# ===========================================================================
# 2. POST /ui/send — HTMX send message
# ===========================================================================

class TestUiSend:
    def test_returns_200(self, client):
        resp = client.post("/ui/send", data={
            "phone": "+919876543201",
            "message_type": "text",
            "body": "Maggi 10 box chahiye",
        })
        assert resp.status_code == 200

    def test_returns_html(self, client):
        resp = client.post("/ui/send", data={
            "phone": "+919876543201",
            "message_type": "text",
            "body": "test message",
        })
        assert "text/html" in resp.headers.get("content-type", "")

    def test_response_contains_bubble(self, client):
        resp = client.post("/ui/send", data={
            "phone": "+919876543201",
            "message_type": "text",
            "body": "Maggi chahiye",
        })
        assert "bubble" in resp.text

    def test_response_contains_inbound_body(self, client):
        resp = client.post("/ui/send", data={
            "phone": "+919876543201",
            "message_type": "text",
            "body": "unique_test_body_xyz",
        })
        assert "unique_test_body_xyz" in resp.text

    def test_audio_type_without_file_returns_200(self, client):
        resp = client.post("/ui/send", data={
            "phone": "+919876543201",
            "message_type": "audio",
            "body": "",
        })
        assert resp.status_code == 200


# ===========================================================================
# 3. GET /ui/approvals
# ===========================================================================

class TestUiApprovals:
    def test_returns_200(self, client):
        resp = client.get("/ui/approvals")
        assert resp.status_code == 200

    def test_returns_html(self, client):
        resp = client.get("/ui/approvals")
        assert "text/html" in resp.headers.get("content-type", "")

    def test_empty_state_message(self, client):
        resp = client.get("/ui/approvals")
        # No pending approvals seeded — should show empty message
        assert "pending" in resp.text.lower() or "approval" in resp.text.lower()

    def test_shows_approval_card_when_exists(self, client, conn):
        """When an approval exists, the card is rendered with Approve/Reject buttons."""
        # Seed a buyer + conversation + order + approval
        conn.execute(
            "INSERT INTO buyers (id, name, phone, route_id, credit_limit) VALUES (?,?,?,?,?)",
            ("b_appr", "Appr Buyer", "+919000000011", "nashik_city", 50000.0),
        )
        conn.commit()
        conv = repo.get_or_create_conversation(conn, "+919000000011")
        order = repo.save_order(conn, buyer_id="b_appr", conversation_id=conv["id"],
                                status="PENDING_APPROVAL", net_total=5000.0)
        repo.save_approval(conn, order_id=order["id"],
                           token=str(uuid.uuid4()), reason="CREDIT_OVERDUE")

        resp = client.get("/ui/approvals")
        assert resp.status_code == 200
        assert "btn-approve" in resp.text or "Approve" in resp.text


# ===========================================================================
# 4. GET /ui/trace/{trace_id} and GET /ui/orders/{order_id}
# ===========================================================================

class TestUiTraceAndOrders:
    def _seed_order_and_trace(self, conn):
        conn.execute(
            "INSERT INTO buyers (id, name, phone, route_id, credit_limit) VALUES (?,?,?,?,?)",
            ("b_trace", "Trace Buyer", "+919000000012", "nashik_city", 50000.0),
        )
        conn.commit()
        conv = repo.get_or_create_conversation(conn, "+919000000012")
        msg = repo.save_message(conn, conversation_id=conv["id"],
                                message_id=_unique_id(), direction="inbound", type_="text")
        order = repo.save_order(conn, buyer_id="b_trace", conversation_id=conv["id"])
        trace = repo.save_trace(conn, message_id=msg["id"], order_id=order["id"],
                                trace_json=json.dumps({
                                    "intent": "new_order",
                                    "language": "hinglish",
                                    "confidence": 0.94,
                                    "matches": [],
                                    "rules": {"stock": "All OK."},
                                    "guard": {"verdict": "SAFE", "reason": ""},
                                    "reply_text": "Order received.",
                                }))
        return order, trace

    def test_trace_200_for_existing(self, client, conn):
        order, trace = self._seed_order_and_trace(conn)
        resp = client.get(f"/ui/trace/{trace['id']}")
        assert resp.status_code == 200

    def test_trace_contains_intent(self, client, conn):
        order, trace = self._seed_order_and_trace(conn)
        resp = client.get(f"/ui/trace/{trace['id']}")
        assert "new_order" in resp.text or "Intent" in resp.text

    def test_trace_404_for_missing(self, client):
        resp = client.get("/ui/trace/nonexistent_trace_id")
        assert resp.status_code == 404

    def test_order_detail_200_for_existing(self, client, conn):
        order, _ = self._seed_order_and_trace(conn)
        resp = client.get(f"/ui/orders/{order['id']}")
        assert resp.status_code == 200

    def test_order_detail_404_for_missing(self, client):
        resp = client.get("/ui/orders/nonexistent_order_id")
        assert resp.status_code == 404


# ===========================================================================
# 5. JSON API endpoints still return JSON (not HTML)
# ===========================================================================

class TestJsonEndpointsUnaffected:
    def test_webhook_post_returns_json(self, client):
        resp = client.post("/webhook/whatsapp", json={
            "from": "+919876543201",
            "message_id": _unique_id(),
            "timestamp": 1700000000,
            "type": "text",
            "body": "test",
        })
        assert resp.status_code == 200
        assert "application/json" in resp.headers.get("content-type", "")
        body = resp.json()
        assert "status" in body
        assert "trace_id" in body

    def test_orders_list_returns_json(self, client):
        resp = client.get("/orders")
        assert resp.status_code == 200
        assert "application/json" in resp.headers.get("content-type", "")
        body = resp.json()
        assert "items" in body

    def test_approvals_list_returns_json(self, client):
        resp = client.get("/approvals")
        assert resp.status_code == 200
        assert "application/json" in resp.headers.get("content-type", "")
        assert isinstance(resp.json(), list)

    def test_webhook_verify_returns_200_with_valid_token(self, client):
        resp = client.get("/webhook/whatsapp?hub.mode=subscribe"
                          "&hub.verify_token=test_token_123&hub.challenge=abc123")
        assert resp.status_code == 200
        assert resp.text == "abc123"
