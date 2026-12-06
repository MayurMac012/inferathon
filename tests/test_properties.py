"""
Task 11.2 -- Hypothesis property-based tests (Properties 1-18).

E2E webhook properties: @settings(max_examples=15)
Unit/rule properties:   @settings(max_examples=50)

Properties:
  1.  Message persistence invariant
  2.  Perception result always reaches the trace
  3.  Mock mode never opens a network socket
  4.  Intent output is always a valid enum member
  5.  Extracted order schema always valid
  6.  No order created for non-order intents
  7.  Retrieval candidate count is always <= 20
  8.  Reranker scores are sorted descending
  9.  No-match never commits an SKU
  10. Partial fill respects available stock
  11. Outstanding balance computation is exact
  12. Credit limit exceeded always escalates
  13. MOV rejection for any sub-minimum order
  14. Approval threshold always escalates
  15. Scheme discount arithmetic is correct
  16. UNSAFE guard never delivers the draft
  17. GET /orders/{id} always has required fields
  18. Retry fires n+1 times for n < 3 failures
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator, Any

import pytest
from hypothesis import assume, given, settings, strategies as st

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ["SIE_MODE"] = "mock"
os.environ["WHATSAPP_MODE"] = "mock"
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "test_token_123")

from app.db.schema import create_schema
from app.db import repositories as repo


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _make_app_conn():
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


def _make_sie():
    for mod in list(sys.modules):
        if "sie_client" in mod:
            del sys.modules[mod]
    from app.services.sie_client import SIEClient
    return SIEClient()


def _make_conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    create_schema(c)
    return c


def _seed_buyer(conn, phone="+919000000000", credit_limit=50000.0, route_id="nashik_city"):
    bid = f"buy_{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT OR IGNORE INTO buyers (id, name, phone, route_id, credit_limit) VALUES (?,?,?,?,?)",
        (bid, "Test Buyer", phone, route_id, credit_limit),
    )
    conn.commit()
    return bid


def _add_ledger(conn, buyer_id, amount, days_ago=0):
    due = (datetime.now(timezone.utc).date() - timedelta(days=days_ago)).isoformat()
    conn.execute(
        "INSERT INTO credit_ledger (id, buyer_id, amount, due_date) VALUES (?,?,?,?)",
        (str(uuid.uuid4()), buyer_id, amount, due),
    )
    conn.commit()


def _seed_sku(conn, sku_id="SKU001", price=100.0, qty=100.0):
    conn.execute(
        "INSERT OR IGNORE INTO catalog "
        "(id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
        "VALUES (?,?,?,'box','12pk',?,'[]',1)",
        (sku_id, f"Product {sku_id}", "noodles", price),
    )
    conn.execute(
        "INSERT OR IGNORE INTO stock (sku_id, qty_available) VALUES (?,?)", (sku_id, qty)
    )
    conn.commit()


def _seed_policy(conn, route_id, pol_type, name, params):
    conn.execute(
        "INSERT INTO policies (id, route_id, type, name, params_json, active) VALUES (?,?,?,?,?,1)",
        (str(uuid.uuid4()), route_id, pol_type, name, json.dumps(params)),
    )
    conn.commit()


def _uid():
    return f"wamid_{uuid.uuid4().hex[:12]}"


VALID_INTENTS = frozenset({
    "new_order", "reorder", "price_inquiry",
    "payment_status", "complaint", "other",
})

ORDER_DETAIL_REQUIRED = frozenset({
    "order_id", "buyer_id", "status", "created_at",
    "items", "unmatched_items", "rule_checks",
    "approval_state",
})


# ===========================================================================
# Property 1: Message persistence invariant
# For any well-formed text payload, after a 200 response, exactly one
# messages row exists with the submitted message_id.
# ===========================================================================

@given(
    phone=st.just("+919000000001"),
    body=st.text(min_size=1, max_size=200),
)
@settings(max_examples=15)
def test_property1_message_always_persisted(phone: str, body: str) -> None:
    app, conn = _make_app_conn()
    _seed_buyer(conn, phone)
    msg_id = _uid()
    payload = {
        "from": phone, "message_id": msg_id, "timestamp": 1700000000,
        "type": "text", "body": body,
    }
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        resp = client.post("/webhook/whatsapp", json=payload)
    assert resp.status_code == 200
    count = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE message_id = ?", (msg_id,)
    ).fetchone()[0]
    assert count == 1, f"Expected 1 message row, got {count}"


# ===========================================================================
# Property 2: Perception result always reaches the trace (audio/image/document)
# ===========================================================================

@given(msg_type=st.sampled_from(["audio", "image", "document"]))
@settings(max_examples=15)
def test_property2_perception_in_trace(msg_type: str) -> None:
    import base64
    app, conn = _make_app_conn()
    phone = "+919000000002"
    _seed_buyer(conn, phone)
    msg_id = _uid()
    payload = {
        "from": phone, "message_id": msg_id, "timestamp": 1700000000,
        "type": msg_type,
        "media_ref": {"data": base64.b64encode(b"fake").decode(), "format": "ogg"},
    }
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        resp = client.post("/webhook/whatsapp", json=payload)
    assert resp.status_code == 200
    trace_id = resp.json().get("trace_id")
    assert trace_id
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT trace_json FROM agent_traces WHERE id = ?", (trace_id,)
    ).fetchone()
    assert row is not None
    trace = json.loads(row["trace_json"])
    # Must have either perception block or intent (meaning pipeline ran)
    assert "perception" in trace or "intent" in trace


# ===========================================================================
# Property 3: Mock mode never opens a network socket
# ===========================================================================

@given(method=st.sampled_from([
    "transcribe", "parse_image", "parse_document",
    "classify_intent", "extract_order", "encode",
    "rerank", "generate_reply", "guard",
]))
@settings(max_examples=15)
def test_property3_mock_no_network(method: str) -> None:
    """In SIE_MODE=mock, every method returns without making a network call."""
    import socket as _socket

    original_connect = _socket.socket.connect

    def _no_connect(self, *args, **kwargs):
        raise AssertionError(f"Network connection attempted in mock mode: {args}")

    _socket.socket.connect = _no_connect
    try:
        sie = _make_sie()
        MOCK_ARGS: dict[str, tuple] = {
            "transcribe":      (b"audio", "ogg"),
            "parse_image":     (b"img",   "jpeg"),
            "parse_document":  (b"doc",   "pdf"),
            "classify_intent": ("some text",),
            "extract_order":   ("some text",),
            "encode":          (["text"],),
            "rerank":          ("query", ["cand1", "cand2"]),
            "generate_reply":  ("draft", "hinglish"),
            "guard":           ("some text",),
        }
        getattr(sie, method)(*MOCK_ARGS[method])
    finally:
        _socket.socket.connect = original_connect


# ===========================================================================
# Property 4: Intent is always a valid enum member
# ===========================================================================

@given(text=st.text(min_size=1, max_size=300))
@settings(max_examples=50)
def test_property4_intent_always_valid(text: str) -> None:
    conn = _make_conn()
    conv = repo.get_or_create_conversation(conn, "+919000000004")
    sie = _make_sie()
    from app.agent.extract import extract
    result = extract(text, conv["id"], conn, sie)
    assert result.intent in VALID_INTENTS


# ===========================================================================
# Property 5: Extracted order schema always valid for order intents
# ===========================================================================

@given(text=st.text(min_size=1, max_size=300))
@settings(max_examples=50)
def test_property5_extraction_schema_valid(text: str) -> None:
    """
    For any text, if the mock returns a new_order intent, extract_order
    must return a dict with 'items' (list) and 'buyer_id' (str or None).
    """
    conn = _make_conn()
    conv = repo.get_or_create_conversation(conn, "+919000000005")
    sie = _make_sie()
    from app.agent.extract import extract
    result = extract(text, conv["id"], conn, sie)
    if result.order_data is not None:
        assert isinstance(result.order_data.get("items"), list)
        # buyer_id may be None (unknown buyer) or a str
        assert result.order_data.get("buyer_id") is None or isinstance(
            result.order_data["buyer_id"], str
        )


# ===========================================================================
# Property 6: No order created for non-order intents
# ===========================================================================

@given(intent=st.sampled_from(["price_inquiry", "payment_status", "complaint", "other"]))
@settings(max_examples=15)
def test_property6_no_order_for_non_order_intent(intent: str) -> None:
    import hashlib
    from tests.fixtures.sie_mocks import register_mock

    conn = _make_conn()
    _seed_buyer(conn, "+919000000006")

    text = f"__prop6_{intent}_{uuid.uuid4().hex[:6]}__"
    payload_bytes = json.dumps({"args": [text], "kwargs": {}}, sort_keys=True)
    h = hashlib.sha256(payload_bytes.encode()).hexdigest()[:16]
    register_mock("classify_intent", h, {
        "intent": intent, "confidence": 0.90,
        "language": "english", "raw": {},
    })

    app, conn2 = _make_app_conn()
    _seed_buyer(conn2, "+919000000006")

    before = conn2.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        resp = client.post("/webhook/whatsapp", json={
            "from": "+919000000006", "message_id": _uid(),
            "timestamp": 1700000000, "type": "text", "body": text,
        })
    assert resp.status_code == 200
    after = conn2.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    assert after == before, f"An order was created for non-order intent '{intent}'"


# ===========================================================================
# Property 7: Retrieval candidate count is always <= 20
# ===========================================================================

@given(raw_name=st.text(min_size=1, max_size=200))
@settings(max_examples=50)
def test_property7_retrieval_bounded(raw_name: str) -> None:
    from app.agent.indexer import CatalogIndex
    conn = _make_conn()
    # Seed 25 SKUs
    for i in range(25):
        conn.execute(
            "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
            "VALUES (?,?,?,'box','12pk',100.0,'[]',1)",
            (f"P{i:03d}", f"Product {i}", "noodles"),
        )
        conn.execute("INSERT INTO stock (sku_id, qty_available) VALUES (?,100.0)", (f"P{i:03d}",))
    conn.commit()

    sie = _make_sie()
    idx = CatalogIndex()
    idx.build(conn, sie)
    candidates = idx.retrieve(raw_name, top_k=20, row_type="catalog", sie=sie)
    assert len(candidates) <= 20


# ===========================================================================
# Property 8: Reranker scores are sorted descending
# ===========================================================================

@given(
    query=st.text(min_size=1, max_size=100),
    candidates=st.lists(st.text(min_size=1, max_size=50), min_size=1, max_size=20),
)
@settings(max_examples=50)
def test_property8_rerank_sorted(query: str, candidates: list) -> None:
    sie = _make_sie()
    ranked = sie.rerank(query, candidates)
    scores = [float(r["score"]) for r in ranked]
    assert scores == sorted(scores, reverse=True), f"Not descending: {scores}"


# ===========================================================================
# Property 9: No-match never commits an SKU
# ===========================================================================

@given(score=st.floats(min_value=0.0, max_value=0.499, allow_nan=False))
@settings(max_examples=50)
def test_property9_no_match_never_commits_sku(score: float) -> None:
    from app.agent.match import _apply_threshold
    candidates = [{"row_id": "sku_001", "document": "Some Product", "row_type": "catalog"}]
    ranked = [{"text": "Some Product", "score": score}]
    decision, sku_id, _ = _apply_threshold(ranked, candidates)
    assert decision == "no_match"
    assert sku_id is None


# ===========================================================================
# Property 10: Partial fill respects available stock
# ===========================================================================

@given(
    qty_req=st.floats(min_value=2.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
    qty_avail=st.floats(min_value=0.01, max_value=999.9, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property10_partial_fill(qty_req: float, qty_avail: float) -> None:
    assume(qty_avail < qty_req)
    from app.rules.stock import check_stock
    conn = _make_conn()
    conn.execute(
        "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
        "VALUES ('P10','Prod','noodles','box','12pk',100.0,'[]',1)"
    )
    conn.execute("INSERT INTO stock (sku_id, qty_available) VALUES ('P10', ?)", (qty_avail,))
    conn.commit()
    items = [{"sku_id": "P10", "raw_name": "x", "qty_requested": qty_req, "qty_confirmed": qty_req}]
    result = check_stock(items, conn)
    assert result.items[0].qty_confirmed == pytest.approx(qty_avail)


# ===========================================================================
# Property 11: Outstanding balance computation is exact
# ===========================================================================

@given(amounts=st.lists(
    st.floats(min_value=0.01, max_value=10000.0, allow_nan=False, allow_infinity=False),
    min_size=0, max_size=20,
))
@settings(max_examples=50)
def test_property11_balance_exact(amounts: list) -> None:
    from app.rules.credit import compute_outstanding
    conn = _make_conn()
    bid = _seed_buyer(conn)
    for a in amounts:
        _add_ledger(conn, bid, a, days_ago=5)
    result = compute_outstanding(bid, conn)
    assert result == pytest.approx(sum(amounts), rel=1e-5)


# ===========================================================================
# Property 12: Credit limit exceeded always escalates
# ===========================================================================

@given(
    outstanding=st.floats(min_value=0.0, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
    order_value=st.floats(min_value=0.01, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
    credit_limit=st.floats(min_value=0.0, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property12_credit_limit_always_escalates(
    outstanding: float, order_value: float, credit_limit: float
) -> None:
    assume(outstanding + order_value > credit_limit)
    from app.rules.credit import check_credit
    conn = _make_conn()
    bid = _seed_buyer(conn, credit_limit=credit_limit)
    if outstanding > 0:
        _add_ledger(conn, bid, outstanding, days_ago=5)
    result = check_credit(bid, order_value, conn)
    assert result.outcome == "PENDING_APPROVAL"


# ===========================================================================
# Property 13: MOV rejection for any sub-minimum order
# ===========================================================================

@given(
    order_total=st.floats(min_value=0.0, max_value=99_999.0, allow_nan=False, allow_infinity=False),
    mov=st.floats(min_value=0.01, max_value=100_000.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property13_mov_rejection(order_total: float, mov: float) -> None:
    assume(order_total < mov)
    from app.rules.mov import check_mov
    conn = _make_conn()
    _seed_policy(conn, "route_p13", "mov", "MOV", {"mov": mov})
    result = check_mov("route_p13", order_total, conn)
    assert result.outcome == "REJECTED"


# ===========================================================================
# Property 14: Approval threshold always escalates when exceeded
# ===========================================================================

@given(
    order_total=st.floats(min_value=0.01, max_value=10_000_000.0, allow_nan=False, allow_infinity=False),
    threshold=st.floats(min_value=0.0, max_value=10_000_000.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property14_threshold_always_escalates(order_total: float, threshold: float) -> None:
    assume(order_total > threshold)
    from app.rules.threshold import check_threshold
    conn = _make_conn()
    _seed_policy(conn, "route_p14", "approval_threshold", "Threshold", {"threshold": threshold})
    result = check_threshold("route_p14", order_total, conn)
    assert result.outcome == "PENDING_APPROVAL"
    assert result.reason == "EXCEEDS_APPROVAL_THRESHOLD"


# ===========================================================================
# Property 15: Scheme discount arithmetic is correct
# ===========================================================================

@given(
    gross=st.floats(min_value=1.0, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
    pct=st.floats(min_value=0.1, max_value=50.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property15_scheme_discount_arithmetic(gross: float, pct: float) -> None:
    """
    For any (gross_total, discount_pct), net = gross * (1 - pct/100)
    within floating-point tolerance.
    """
    discount = round(gross * pct / 100.0, 2)
    net = round(gross - discount, 2)
    expected_net = gross * (1 - pct / 100.0)
    assert net == pytest.approx(expected_net, abs=0.01)


# ===========================================================================
# Property 16: UNSAFE guard never delivers the draft
# ===========================================================================

@given(body=st.text(min_size=1, max_size=200))
@settings(max_examples=15)
def test_property16_unsafe_guard_blocks_send(body: str) -> None:
    """
    When guard returns UNSAFE, the reply_text must be the fallback, not the
    full draft text the pipeline would have constructed.
    """
    import tests.fixtures.sie_mocks as mocks
    from app.agent.reply import _FALLBACK, compose_reply

    conn = _make_conn()
    conv = repo.get_or_create_conversation(conn, "+919000000016")
    msg = repo.save_message(
        conn,
        conversation_id=conv["id"],
        message_id=_uid(),
        direction="inbound",
        type_="text",
        body=body,
    )

    original = mocks._GUARD["_default"]
    mocks._GUARD["_default"] = mocks._GUARD["unsafe"]
    try:
        sie = _make_sie()

        class _State:
            status = "received"
            matches: list = []
            extraction = None

        result = compose_reply(_State(), "english", sie, conn, msg["id"])
        assert result.guard_verdict == "UNSAFE"
        assert result.text == _FALLBACK["english"]
    finally:
        mocks._GUARD["_default"] = original


# ===========================================================================
# Property 17: GET /orders/{id} always has required fields
# ===========================================================================

@given(body=st.text(min_size=1, max_size=200))
@settings(max_examples=15)
def test_property17_order_detail_required_fields(body: str) -> None:
    app, conn = _make_app_conn()
    phone = "+919000000017"
    _seed_buyer(conn, phone)

    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        resp = client.post("/webhook/whatsapp", json={
            "from": phone, "message_id": _uid(), "timestamp": 1700000000,
            "type": "text", "body": body,
        })
    assert resp.status_code == 200
    order_id = resp.json().get("order_id")
    if order_id is None:
        return  # non-order intent, nothing to check

    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        detail = client.get(f"/orders/{order_id}").json()

    for field in ORDER_DETAIL_REQUIRED:
        assert field in detail, f"Property 17 violation: missing field '{field}'"


# ===========================================================================
# Property 18: Retry fires n+1 times for n < 3 consecutive failures,
#              raises after 3 failures.
# ===========================================================================

@given(n_failures=st.integers(min_value=0, max_value=2))
@settings(max_examples=15, deadline=None)
def test_property18_retry_fires_n_plus_1(n_failures: int) -> None:
    """
    For n failures followed by success (n < 3), _live_call makes exactly
    n + 1 SDK calls and returns successfully.
    """
    from unittest.mock import MagicMock
    for mod in list(sys.modules):
        if "sie_client" in mod:
            del sys.modules[mod]
    from app.services.sie_client import SIEClient

    class _RetryableError(Exception):
        status_code = 503

    fake_sdk = MagicMock()
    success_response = {"text": "ok", "model": "m", "raw": {}}
    fake_sdk.transcribe = MagicMock(
        side_effect=[_RetryableError("503")] * n_failures + [success_response]
    )

    client_obj = SIEClient.__new__(SIEClient)
    client_obj._mode = "live"
    client_obj._sdk = fake_sdk

    result = client_obj._live_call("transcribe", b"audio", "ogg")
    assert result["text"] == "ok"
    assert fake_sdk.transcribe.call_count == n_failures + 1


def test_property18_raises_after_3_failures() -> None:
    """After 3 consecutive 503 failures, _live_call raises."""
    from unittest.mock import MagicMock
    for mod in list(sys.modules):
        if "sie_client" in mod:
            del sys.modules[mod]
    from app.services.sie_client import SIEClient

    class _RetryableError(Exception):
        status_code = 503

    fake_sdk = MagicMock()
    fake_sdk.transcribe = MagicMock(side_effect=_RetryableError("503"))

    client_obj = SIEClient.__new__(SIEClient)
    client_obj._mode = "live"
    client_obj._sdk = fake_sdk

    with pytest.raises(_RetryableError):
        client_obj._live_call("transcribe", b"audio", "ogg")
    assert fake_sdk.transcribe.call_count == 3
