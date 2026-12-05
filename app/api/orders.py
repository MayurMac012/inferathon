"""
Tasks 3.4 + 8.1 + 8.2 + 8.3 -- Orders and traces read API.

GET /orders/{order_id}   -- full OrderDetail with all required fields
GET /orders              -- paginated list (buyer_id / status filters)
GET /traces/{trace_id}   -- full ReasoningTrace JSON
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter()


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------

class OrderItemDetail(BaseModel):
    id: str
    raw_name: str
    sku_id: str | None = None
    sku_name: str | None = None
    qty_requested: float
    qty_confirmed: float
    unit: str | None = None
    pack_size: str | None = None
    confidence: float | None = None
    match_decision: str | None = None
    status: str


class UnmatchedItem(BaseModel):
    raw_name: str
    reason: str


class RuleCheckResult(BaseModel):
    check_name: str
    outcome: str
    explanation: str


class SchemeApplied(BaseModel):
    scheme_name: str
    discount_pct: float
    discount_amount: float


class OrderDetail(BaseModel):
    order_id: str
    buyer_id: str
    conversation_id: str
    status: str
    gross_total: float
    discount_amount: float
    net_total: float
    scheme_name: str | None = None
    scheme_applied: SchemeApplied | None = None
    result_json: Any = None
    created_at: str
    updated_at: str
    items: list[OrderItemDetail] = []
    unmatched_items: list[UnmatchedItem] = []
    rule_checks: list[RuleCheckResult] = []
    approval_state: str | None = None
    reply_text: str | None = None
    trace_id: str | None = None


class OrderSummary(BaseModel):
    order_id: str
    buyer_id: str
    status: str
    net_total: float
    created_at: str


class OrdersPage(BaseModel):
    items: list[OrderSummary]
    total: int
    page: int
    page_size: int


class ReasoningTrace(BaseModel):
    trace_id: str
    message_id: str
    order_id: str | None = None
    trace_json: Any
    created_at: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_conn() -> sqlite3.Connection:
    from app.main import get_db
    return get_db()


def _get_sku_name(conn: sqlite3.Connection, sku_id: str | None) -> str | None:
    if sku_id is None:
        return None
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT name FROM catalog WHERE id = ?", (sku_id,)).fetchone()
    return row["name"] if row else None


def _get_approval_state(conn: sqlite3.Connection, order_id: str) -> str | None:
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT decided_at, decided_by FROM approvals WHERE order_id = ? ORDER BY created_at DESC LIMIT 1",
        (order_id,),
    ).fetchone()
    if row is None:
        return None
    if row["decided_at"] is None:
        return "PENDING"
    return "DECIDED"


def _extract_rule_checks(trace_json: dict[str, Any]) -> list[RuleCheckResult]:
    """Pull rule check summaries from the stored trace JSON."""
    rules = trace_json.get("rules", {})
    if not rules:
        return []
    checks = []
    for check_name, explanation in rules.items():
        if isinstance(explanation, str):
            # Infer outcome from explanation text heuristics
            low = explanation.lower()
            if "pending_approval" in low or "overdue" in low or "exceeds" in low:
                outcome = "PENDING_APPROVAL"
            elif "rejected" in low or "below minimum" in low:
                outcome = "REJECTED"
            else:
                outcome = "OK"
            checks.append(RuleCheckResult(
                check_name=check_name,
                outcome=outcome,
                explanation=explanation,
            ))
    return checks


def _get_latest_trace(conn: sqlite3.Connection, order_id: str) -> tuple[str | None, dict]:
    """Return (trace_id, trace_json_dict) for the most recent trace for this order."""
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT id, trace_json FROM agent_traces WHERE order_id = ? ORDER BY created_at DESC LIMIT 1",
        (order_id,),
    ).fetchone()
    if row is None:
        return None, {}
    try:
        return row["id"], json.loads(row["trace_json"])
    except (json.JSONDecodeError, TypeError):
        return row["id"], {}


# ---------------------------------------------------------------------------
# GET /orders/{order_id}
# ---------------------------------------------------------------------------

@router.get("/orders/{order_id}", response_model=OrderDetail)
async def get_order(order_id: str) -> OrderDetail:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row

    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Order {order_id!r} not found")

    order = dict(row)

    # Items
    items_rows = conn.execute(
        "SELECT * FROM order_items WHERE order_id = ?", (order_id,)
    ).fetchall()

    matched_items = []
    unmatched_items = []
    for r in items_rows:
        d = dict(r)
        sku_name = _get_sku_name(conn, d.get("sku_id"))
        if d.get("match_decision") in ("matched", None) and d.get("sku_id"):
            matched_items.append(OrderItemDetail(
                id=d["id"],
                raw_name=d["raw_name"],
                sku_id=d.get("sku_id"),
                sku_name=sku_name,
                qty_requested=d.get("qty_requested", 0.0),
                qty_confirmed=d.get("qty_confirmed", 0.0),
                unit=d.get("unit"),
                pack_size=d.get("pack_size"),
                confidence=d.get("confidence"),
                match_decision=d.get("match_decision"),
                status=d.get("status", "PENDING"),
            ))
        elif d.get("match_decision") == "no_match":
            unmatched_items.append(UnmatchedItem(
                raw_name=d["raw_name"],
                reason="No matching SKU found in catalog.",
            ))
        elif d.get("match_decision") == "ambiguous":
            unmatched_items.append(UnmatchedItem(
                raw_name=d["raw_name"],
                reason="Ambiguous — awaiting buyer clarification.",
            ))
        else:
            # Include in matched list regardless
            matched_items.append(OrderItemDetail(
                id=d["id"],
                raw_name=d["raw_name"],
                sku_id=d.get("sku_id"),
                sku_name=sku_name,
                qty_requested=d.get("qty_requested", 0.0),
                qty_confirmed=d.get("qty_confirmed", 0.0),
                unit=d.get("unit"),
                pack_size=d.get("pack_size"),
                confidence=d.get("confidence"),
                match_decision=d.get("match_decision"),
                status=d.get("status", "PENDING"),
            ))

    # Trace
    trace_id, trace_json = _get_latest_trace(conn, order_id)

    # Rule checks from trace
    rule_checks = _extract_rule_checks(trace_json)

    # Reply text from trace
    reply_text = trace_json.get("reply_text")

    # Approval state
    approval_state = _get_approval_state(conn, order_id)

    # Scheme applied
    scheme_applied: SchemeApplied | None = None
    if order.get("scheme_name") and order.get("discount_amount", 0.0) > 0:
        # Reconstruct discount_pct from amounts
        gross = order.get("gross_total", 0.0)
        disc = order.get("discount_amount", 0.0)
        pct = (disc / gross * 100.0) if gross > 0 else 0.0
        scheme_applied = SchemeApplied(
            scheme_name=order["scheme_name"],
            discount_pct=round(pct, 2),
            discount_amount=disc,
        )

    return OrderDetail(
        order_id=order["id"],
        buyer_id=order["buyer_id"],
        conversation_id=order["conversation_id"],
        status=order["status"],
        gross_total=order.get("gross_total", 0.0),
        discount_amount=order.get("discount_amount", 0.0),
        net_total=order.get("net_total", 0.0),
        scheme_name=order.get("scheme_name"),
        scheme_applied=scheme_applied,
        result_json=json.loads(order["result_json"]) if order.get("result_json") else None,
        created_at=order["created_at"],
        updated_at=order["updated_at"],
        items=matched_items,
        unmatched_items=unmatched_items,
        rule_checks=rule_checks,
        approval_state=approval_state,
        reply_text=reply_text,
        trace_id=trace_id,
    )


# ---------------------------------------------------------------------------
# GET /orders
# ---------------------------------------------------------------------------

@router.get("/orders", response_model=OrdersPage)
async def list_orders(
    buyer_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> OrdersPage:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row

    sql = "SELECT * FROM orders WHERE 1=1"
    params: list[Any] = []
    if buyer_id:
        sql += " AND buyer_id = ?"
        params.append(buyer_id)
    if status:
        sql += " AND status = ?"
        params.append(status)

    count_sql = sql.replace("SELECT *", "SELECT COUNT(*)", 1)
    total = conn.execute(count_sql, params).fetchone()[0]

    sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
    params += [page_size, (page - 1) * page_size]
    rows = conn.execute(sql, params).fetchall()

    return OrdersPage(
        items=[
            OrderSummary(
                order_id=r["id"],
                buyer_id=r["buyer_id"],
                status=r["status"],
                net_total=r["net_total"],
                created_at=r["created_at"],
            )
            for r in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------------------
# GET /traces/{trace_id}
# ---------------------------------------------------------------------------

@router.get("/traces/{trace_id}", response_model=ReasoningTrace)
async def get_trace(trace_id: str) -> ReasoningTrace:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row

    row = conn.execute(
        "SELECT * FROM agent_traces WHERE id = ?", (trace_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id!r} not found")

    t = dict(row)
    try:
        trace_json = json.loads(t["trace_json"]) if t.get("trace_json") else {}
    except (json.JSONDecodeError, TypeError):
        trace_json = {}

    return ReasoningTrace(
        trace_id=t["id"],
        message_id=t["message_id"],
        order_id=t.get("order_id"),
        trace_json=trace_json,
        created_at=t["created_at"],
    )
