"""
Task 8.5 -- Tests for GET /orders/{id}, GET /orders, GET /traces/{id}.

Uses FastAPI TestClient with in-memory SQLite (function scope).
Covers:
  - GET /orders/{id}: 404 on missing, 200 with all required fields (Property 17)
  - GET /orders: pagination, buyer_id filter, status filter
  - GET /traces/{id}: 404 on missing, 200 with non-empty trace_json
  - scheme_applied populated when discount > 0
  - unmatched_items populated for no_match / ambiguous items
  - rule_checks extracted from trace JSON
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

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

    _conn = sqlite3.connect(":memory:", check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    create_schema(_conn)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        import app.main as m
        m._conn = _conn
        yield
        m._conn = None

    app = FastAPI(lifespan=lifespan)
    app.include_router(webhook_router)
    app.include_router(orders_router)
    app.include_router(approvals_router)
    return app, _conn


@pytest.fixture(scope="function")
def app_and_conn():
    return _make_test_app()


@pytest.fixture(scope="function")
def client(app_and_conn):
    app, conn = app_and_conn
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="function")
def conn(app_and_conn):
    _, c = app_and_conn
    return c


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------

def _seed_buyer(conn, buyer_id="b1", route_id="route_a", credit_limit=50000.0):
    conn.execute(
        "INSERT OR IGNORE INTO buyers (id, name, phone, route_id, credit_limit) VALUES (?,?,?,?,?)",
        (buyer_id, "Test Buyer", f"+91000{buyer_id[-2:]}", route_id, credit_limit),
    )
    conn.commit()
    return buyer_id


def _seed_conversation(conn, buyer_id="b1", phone=None):
    p = phone or f"+91000{buyer_id[-2:]}"
    return repo.get_or_create_conversation(conn, p)


def _seed_message(conn, conv_id):
    return repo.save_message(
        conn,
        conversation_id=conv_id,
        message_id=f"wamid_{uuid.uuid4().hex[:8]}",
        direction="inbound",
        type_="text",
        body="test",
    )


def _seed_full_order(conn, buyer_id="b1", status="DRAFT"):
    """Create buyer, conversation, order, item, and trace."""
    _seed_buyer(conn, buyer_id)
    conv = _seed_conversation(conn, buyer_id)
    msg = _seed_message(conn, conv["id"])

    order = repo.save_order(
        conn,
        buyer_id=buyer_id,
        conversation_id=conv["id"],
        status=status,
        gross_total=1500.0,
        discount_amount=75.0,
        net_total=1425.0,
        scheme_name="Bulk 5pct",
    )

    # Matched item
    conn.execute(
        "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
        "VALUES ('sku_m1','Maggi Noodles 12pk','noodles','box','12pk',150.0,'[]',1)",
    )
    conn.execute(
        "INSERT INTO order_items (id, order_id, raw_name, sku_id, qty_requested, qty_confirmed, "
        "confidence, match_decision, status) VALUES (?,?,?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), order["id"], "Maggi 12 wala", "sku_m1", 10.0, 10.0, 0.92, "matched", "OK"),
    )
    # Unmatched item
    conn.execute(
        "INSERT INTO order_items (id, order_id, raw_name, qty_requested, qty_confirmed, "
        "match_decision, status) VALUES (?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), order["id"], "unknown_item_xyz", 1.0, 0.0, "no_match", "PENDING"),
    )
    conn.commit()

    trace = repo.save_trace(
        conn,
        message_id=msg["id"],
        order_id=order["id"],
        trace_json=json.dumps({
            "intent": "new_order",
            "language": "hinglish",
            "rules": {
                "stock": "All items confirmed.",
                "credit": "Credit OK.",
                "mov": "MOV met.",
            },
            "guard": {"verdict": "SAFE", "reason": ""},
            "reply_text": "Aapka order draft mein hai.",
        }),
    )

    return order, trace, conv


# ===========================================================================
# GET /orders/{order_id}
# ===========================================================================

class TestGetOrderById:
    def test_404_on_missing_order(self, client):
        resp = client.get("/orders/nonexistent_order_id")
        assert resp.status_code == 404

    def test_200_with_all_required_fields(self, client, conn):
        order, trace, _ = _seed_full_order(conn)
        resp = client.get(f"/orders/{order['id']}")
        assert resp.status_code == 200
        body = resp.json()

        # Required top-level fields (Requirement 10.1)
        for field in (
            "order_id", "buyer_id", "status", "created_at",
            "items", "unmatched_items", "rule_checks",
            "scheme_applied", "approval_state",
        ):
            assert field in body, f"Missing field: {field}"

    def test_items_list_populated(self, client, conn):
        order, _, _ = _seed_full_order(conn)
        resp = client.get(f"/orders/{order['id']}")
        body = resp.json()
        assert isinstance(body["items"], list)
        assert len(body["items"]) >= 1

    def test_unmatched_items_populated(self, client, conn):
        order, _, _ = _seed_full_order(conn)
        resp = client.get(f"/orders/{order['id']}")
        body = resp.json()
        assert isinstance(body["unmatched_items"], list)
        assert len(body["unmatched_items"]) >= 1
        assert body["unmatched_items"][0]["raw_name"] == "unknown_item_xyz"

    def test_scheme_applied_populated(self, client, conn):
        order, _, _ = _seed_full_order(conn)
        resp = client.get(f"/orders/{order['id']}")
        body = resp.json()
        assert body["scheme_applied"] is not None
        assert body["scheme_applied"]["scheme_name"] == "Bulk 5pct"
        assert body["scheme_applied"]["discount_amount"] == 75.0

    def test_rule_checks_extracted_from_trace(self, client, conn):
        order, _, _ = _seed_full_order(conn)
        resp = client.get(f"/orders/{order['id']}")
        body = resp.json()
        assert isinstance(body["rule_checks"], list)
        # Trace has stock/credit/mov entries
        assert len(body["rule_checks"]) >= 1
        for rc in body["rule_checks"]:
            assert "check_name" in rc
            assert "outcome" in rc
            assert "explanation" in rc

    def test_trace_id_present(self, client, conn):
        order, trace, _ = _seed_full_order(conn)
        resp = client.get(f"/orders/{order['id']}")
        body = resp.json()
        assert body["trace_id"] == trace["id"]

    def test_item_has_sku_name(self, client, conn):
        order, _, _ = _seed_full_order(conn)
        resp = client.get(f"/orders/{order['id']}")
        body = resp.json()
        matched = [i for i in body["items"] if i.get("sku_id") == "sku_m1"]
        assert len(matched) >= 1
        assert matched[0]["sku_name"] == "Maggi Noodles 12pk"

    def test_no_scheme_when_no_discount(self, client, conn):
        """When discount_amount == 0, scheme_applied should be None."""
        _seed_buyer(conn, "b_nodiscount")
        conv = _seed_conversation(conn, "b_nodiscount")
        order = repo.save_order(
            conn, buyer_id="b_nodiscount", conversation_id=conv["id"],
            status="DRAFT", gross_total=500.0, net_total=500.0
        )
        resp = client.get(f"/orders/{order['id']}")
        assert resp.status_code == 200
        assert resp.json()["scheme_applied"] is None


# ===========================================================================
# GET /orders (list + filters)
# ===========================================================================

class TestListOrders:
    def test_empty_list_initially(self, client):
        resp = client.get("/orders")
        assert resp.status_code == 200
        body = resp.json()
        assert "items" in body
        assert "total" in body
        assert isinstance(body["items"], list)

    def test_returns_seeded_order(self, client, conn):
        order, _, _ = _seed_full_order(conn, "b_list1")
        resp = client.get("/orders")
        assert resp.status_code == 200
        ids = [o["order_id"] for o in resp.json()["items"]]
        assert order["id"] in ids

    def test_filter_by_buyer_id(self, client, conn):
        order, _, _ = _seed_full_order(conn, "b_filter1")
        # Different buyer
        _seed_buyer(conn, "b_other")
        conv2 = _seed_conversation(conn, "b_other", phone="+910000099")
        repo.save_order(conn, buyer_id="b_other", conversation_id=conv2["id"])

        resp = client.get("/orders", params={"buyer_id": "b_filter1"})
        body = resp.json()
        assert all(o["buyer_id"] == "b_filter1" for o in body["items"])

    def test_filter_by_status(self, client, conn):
        _seed_full_order(conn, "b_st1", status="DRAFT")
        _seed_buyer(conn, "b_st2")
        conv2 = _seed_conversation(conn, "b_st2", phone="+910000098")
        repo.save_order(conn, buyer_id="b_st2", conversation_id=conv2["id"], status="CONFIRMED")

        resp = client.get("/orders", params={"status": "CONFIRMED"})
        body = resp.json()
        assert all(o["status"] == "CONFIRMED" for o in body["items"])

    def test_pagination(self, client, conn):
        buyer_id = "b_page"
        _seed_buyer(conn, buyer_id)
        conv = _seed_conversation(conn, buyer_id, phone="+910000097")
        for _ in range(5):
            repo.save_order(conn, buyer_id=buyer_id, conversation_id=conv["id"])

        resp1 = client.get("/orders", params={"buyer_id": buyer_id, "page": 1, "page_size": 2})
        resp2 = client.get("/orders", params={"buyer_id": buyer_id, "page": 2, "page_size": 2})
        body1 = resp1.json()
        body2 = resp2.json()

        assert len(body1["items"]) == 2
        assert len(body2["items"]) == 2
        assert body1["total"] == 5

        ids1 = {o["order_id"] for o in body1["items"]}
        ids2 = {o["order_id"] for o in body2["items"]}
        assert ids1.isdisjoint(ids2)

    def test_page_size_default_20(self, client, conn):
        resp = client.get("/orders")
        body = resp.json()
        assert body["page_size"] == 20
        assert body["page"] == 1


# ===========================================================================
# GET /traces/{trace_id}
# ===========================================================================

class TestGetTrace:
    def test_404_on_missing_trace(self, client):
        resp = client.get("/traces/nonexistent_trace")
        assert resp.status_code == 404

    def test_200_with_trace_json(self, client, conn):
        _, trace, _ = _seed_full_order(conn, "b_trace1")
        resp = client.get(f"/traces/{trace['id']}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["trace_id"] == trace["id"]
        assert isinstance(body["trace_json"], dict)
        assert len(body["trace_json"]) > 0

    def test_trace_contains_intent(self, client, conn):
        _, trace, _ = _seed_full_order(conn, "b_trace2")
        resp = client.get(f"/traces/{trace['id']}")
        body = resp.json()
        assert "intent" in body["trace_json"]

    def test_trace_message_id_present(self, client, conn):
        _, trace, _ = _seed_full_order(conn, "b_trace3")
        resp = client.get(f"/traces/{trace['id']}")
        body = resp.json()
        assert "message_id" in body
        assert body["message_id"]

    def test_trace_order_id_matches(self, client, conn):
        order, trace, _ = _seed_full_order(conn, "b_trace4")
        resp = client.get(f"/traces/{trace['id']}")
        body = resp.json()
        assert body["order_id"] == order["id"]


# ===========================================================================
# Property 17: GET /orders/{id} always has required fields for any seeded order
# ===========================================================================

def test_property17_order_detail_required_fields(client, conn):
    """
    Property 17: for any order that exists, GET /orders/{id} returns
    a response containing all required fields with correct types.
    """
    REQUIRED_FIELDS = [
        "order_id", "buyer_id", "status", "created_at",
        "items", "unmatched_items", "rule_checks",
        "scheme_applied", "approval_state",
    ]
    order, _, _ = _seed_full_order(conn, "b_prop17")
    resp = client.get(f"/orders/{order['id']}")
    assert resp.status_code == 200
    body = resp.json()
    for f in REQUIRED_FIELDS:
        assert f in body, f"Property 17 violation: missing field '{f}'"
    assert isinstance(body["items"], list)
    assert isinstance(body["unmatched_items"], list)
    assert isinstance(body["rule_checks"], list)
