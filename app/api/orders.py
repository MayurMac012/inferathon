"""
Task 3.4 -- Orders and traces read API.

GET /orders/{order_id}   -- full OrderDetail
GET /orders              -- paginated list (optional buyer_id / status filters)
GET /traces/{trace_id}   -- full ReasoningTrace by agent_traces.id
"""

from __future__ import annotations

import json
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
    sku_id: str | None
    qty_requested: float
    qty_confirmed: float
    unit: str | None
    pack_size: str | None
    confidence: float | None
    match_decision: str | None
    status: str


class OrderDetail(BaseModel):
    order_id: str
    buyer_id: str
    conversation_id: str
    status: str
    gross_total: float
    discount_amount: float
    net_total: float
    scheme_name: str | None
    result_json: Any
    created_at: str
    updated_at: str
    items: list[OrderItemDetail] = []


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
    order_id: str | None
    trace_json: Any
    created_at: str


# ---------------------------------------------------------------------------
# Dependency: DB connection
# ---------------------------------------------------------------------------

def _get_conn():  # type: ignore[return]
    from app.main import get_db
    return get_db()


# ---------------------------------------------------------------------------
# GET /orders/{order_id}
# ---------------------------------------------------------------------------

@router.get("/orders/{order_id}", response_model=OrderDetail)
async def get_order(order_id: str) -> OrderDetail:
    conn = _get_conn()
    conn.row_factory = __import__("sqlite3").Row

    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Order {order_id!r} not found")

    order = dict(row)
    items_rows = conn.execute(
        "SELECT * FROM order_items WHERE order_id = ?", (order_id,)
    ).fetchall()
    items = [OrderItemDetail(**dict(r)) for r in items_rows]

    return OrderDetail(
        order_id=order["id"],
        buyer_id=order["buyer_id"],
        conversation_id=order["conversation_id"],
        status=order["status"],
        gross_total=order["gross_total"],
        discount_amount=order["discount_amount"],
        net_total=order["net_total"],
        scheme_name=order["scheme_name"],
        result_json=json.loads(order["result_json"]) if order["result_json"] else None,
        created_at=order["created_at"],
        updated_at=order["updated_at"],
        items=items,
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
    conn.row_factory = __import__("sqlite3").Row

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
    conn.row_factory = __import__("sqlite3").Row

    row = conn.execute(
        "SELECT * FROM agent_traces WHERE id = ?", (trace_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id!r} not found")

    t = dict(row)
    return ReasoningTrace(
        trace_id=t["id"],
        message_id=t["message_id"],
        order_id=t["order_id"],
        trace_json=json.loads(t["trace_json"]) if t["trace_json"] else {},
        created_at=t["created_at"],
    )
