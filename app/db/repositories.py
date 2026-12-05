"""
Task 2.3 -- Parameterised sqlite3 data-access functions.

Every function takes an explicit sqlite3.Connection argument so callers
control transaction boundaries and tests can pass an in-memory connection.

The 12 required operations are implemented here:
  1.  get_or_create_conversation
  2.  save_message
  3.  save_order
  4.  save_order_items
  5.  save_trace
  6.  get_buyer
  7.  get_stock
  8.  get_credit_ledger
  9.  get_policies
  10. save_approval
  11. get_approval
  12. update_approval
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id() -> str:
    return str(uuid.uuid4())


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def _rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 1. get_or_create_conversation
# ---------------------------------------------------------------------------

def get_or_create_conversation(
    conn: sqlite3.Connection,
    buyer_phone: str,
    language: str = "hinglish",
) -> dict[str, Any]:
    """
    Return the conversation row for *buyer_phone*, creating it if absent.
    """
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        "SELECT * FROM conversations WHERE buyer_phone = ?", (buyer_phone,)
    )
    row = _row_to_dict(cur.fetchone())
    if row is not None:
        return row

    conv_id = _new_id()
    conn.execute(
        """
        INSERT INTO conversations (id, buyer_phone, language, updated_at)
        VALUES (?, ?, ?, ?)
        """,
        (conv_id, buyer_phone, language, _now()),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,))
    return _row_to_dict(cur.fetchone())  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 2. save_message
# ---------------------------------------------------------------------------

def save_message(
    conn: sqlite3.Connection,
    *,
    conversation_id: str,
    message_id: str,
    direction: str,
    type_: str,
    body: str | None = None,
    media_ref: str | None = None,
    raw_payload: str | None = None,
) -> dict[str, Any]:
    """Insert a message row and return it."""
    row_id = _new_id()
    created_at = _now()
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        INSERT INTO messages
            (id, conversation_id, message_id, direction, type, body,
             media_ref, raw_payload, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (row_id, conversation_id, message_id, direction, type_,
         body, media_ref, raw_payload, created_at),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM messages WHERE id = ?", (row_id,))
    return _row_to_dict(cur.fetchone())  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 3. save_order
# ---------------------------------------------------------------------------

def save_order(
    conn: sqlite3.Connection,
    *,
    buyer_id: str,
    conversation_id: str,
    status: str = "DRAFT",
    gross_total: float = 0.0,
    discount_amount: float = 0.0,
    net_total: float = 0.0,
    scheme_name: str | None = None,
    result_json: str | None = None,
    order_id: str | None = None,
) -> dict[str, Any]:
    """Insert or replace an order row and return it."""
    row_id = order_id or _new_id()
    now = _now()
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        INSERT INTO orders
            (id, buyer_id, conversation_id, status, gross_total,
             discount_amount, net_total, scheme_name, result_json,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (row_id, buyer_id, conversation_id, status, gross_total,
         discount_amount, net_total, scheme_name, result_json, now, now),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM orders WHERE id = ?", (row_id,))
    return _row_to_dict(cur.fetchone())  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 4. save_order_items
# ---------------------------------------------------------------------------

def save_order_items(
    conn: sqlite3.Connection,
    order_id: str,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Insert a list of order-item dicts and return all rows for *order_id*.

    Each dict may contain: raw_name, sku_id, qty_requested, qty_confirmed,
    unit, pack_size, confidence, match_decision, status.
    """
    conn.row_factory = sqlite3.Row
    for item in items:
        conn.execute(
            """
            INSERT INTO order_items
                (id, order_id, raw_name, sku_id, qty_requested, qty_confirmed,
                 unit, pack_size, confidence, match_decision, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _new_id(),
                order_id,
                item.get("raw_name", ""),
                item.get("sku_id"),
                item.get("qty_requested", 0.0),
                item.get("qty_confirmed", 0.0),
                item.get("unit"),
                item.get("pack_size"),
                item.get("confidence"),
                item.get("match_decision"),
                item.get("status", "PENDING"),
            ),
        )
    conn.commit()
    cur = conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,))
    return _rows_to_dicts(cur.fetchall())


# ---------------------------------------------------------------------------
# 5. save_trace
# ---------------------------------------------------------------------------

def save_trace(
    conn: sqlite3.Connection,
    *,
    message_id: str,
    order_id: str | None = None,
    trace_json: str = "{}",
) -> dict[str, Any]:
    """Insert an agent_traces row and return it."""
    row_id = _new_id()
    created_at = _now()
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        INSERT INTO agent_traces (id, message_id, order_id, trace_json, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (row_id, message_id, order_id, trace_json, created_at),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM agent_traces WHERE id = ?", (row_id,))
    return _row_to_dict(cur.fetchone())  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 6. get_buyer
# ---------------------------------------------------------------------------

def get_buyer(conn: sqlite3.Connection, buyer_id: str) -> dict[str, Any] | None:
    """Return the buyers row for *buyer_id*, or None if not found."""
    conn.row_factory = sqlite3.Row
    cur = conn.execute("SELECT * FROM buyers WHERE id = ?", (buyer_id,))
    return _row_to_dict(cur.fetchone())


def get_buyer_by_phone(conn: sqlite3.Connection, phone: str) -> dict[str, Any] | None:
    """Return the buyers row for *phone*, or None if not found."""
    conn.row_factory = sqlite3.Row
    cur = conn.execute("SELECT * FROM buyers WHERE phone = ?", (phone,))
    return _row_to_dict(cur.fetchone())


def get_or_create_buyer_stub(
    conn: sqlite3.Connection,
    phone: str,
) -> dict[str, Any]:
    """
    Return the buyer row for *phone*, creating a stub row if absent.
    The stub uses route_id='nashik_city' and credit_limit=0.0.
    """
    existing = get_buyer_by_phone(conn, phone)
    if existing is not None:
        return existing

    buyer_id = _new_id()
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        INSERT INTO buyers (id, name, phone, route_id, credit_limit)
        VALUES (?, 'Unknown', ?, 'nashik_city', 0.0)
        """,
        (buyer_id, phone),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM buyers WHERE id = ?", (buyer_id,))
    return _row_to_dict(cur.fetchone())  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 7. get_stock
# ---------------------------------------------------------------------------

def get_stock(conn: sqlite3.Connection, sku_id: str) -> dict[str, Any] | None:
    """Return the stock row for *sku_id*, or None if not found."""
    conn.row_factory = sqlite3.Row
    cur = conn.execute("SELECT * FROM stock WHERE sku_id = ?", (sku_id,))
    return _row_to_dict(cur.fetchone())


# ---------------------------------------------------------------------------
# 8. get_credit_ledger
# ---------------------------------------------------------------------------

def get_credit_ledger(
    conn: sqlite3.Connection,
    buyer_id: str,
) -> list[dict[str, Any]]:
    """Return all credit_ledger rows for *buyer_id*, newest first."""
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        "SELECT * FROM credit_ledger WHERE buyer_id = ? ORDER BY due_date DESC",
        (buyer_id,),
    )
    return _rows_to_dicts(cur.fetchall())


# ---------------------------------------------------------------------------
# 9. get_policies
# ---------------------------------------------------------------------------

def get_policies(
    conn: sqlite3.Connection,
    route_id: str,
    type_: str | None = None,
    active_only: bool = True,
) -> list[dict[str, Any]]:
    """
    Return policy rows for *route_id*.
    Pass type_='scheme' etc. to filter by type.
    active_only=True (default) excludes inactive rows.
    """
    conn.row_factory = sqlite3.Row
    sql = "SELECT * FROM policies WHERE route_id = ?"
    params: list[Any] = [route_id]
    if type_ is not None:
        sql += " AND type = ?"
        params.append(type_)
    if active_only:
        sql += " AND active = 1"
    cur = conn.execute(sql, params)
    return _rows_to_dicts(cur.fetchall())


# ---------------------------------------------------------------------------
# 10. save_approval
# ---------------------------------------------------------------------------

def save_approval(
    conn: sqlite3.Connection,
    *,
    order_id: str,
    token: str,
    reason: str,
    snapshot_json: str | None = None,
    approval_id: str | None = None,
) -> dict[str, Any]:
    """Insert an approvals row and return it."""
    row_id = approval_id or _new_id()
    created_at = _now()
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        INSERT INTO approvals
            (id, order_id, token, reason, snapshot_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (row_id, order_id, token, reason, snapshot_json, created_at),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM approvals WHERE id = ?", (row_id,))
    return _row_to_dict(cur.fetchone())  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 11. get_approval
# ---------------------------------------------------------------------------

def get_approval(
    conn: sqlite3.Connection,
    approval_id: str,
) -> dict[str, Any] | None:
    """Return an approvals row by its primary key, or None."""
    conn.row_factory = sqlite3.Row
    cur = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,))
    return _row_to_dict(cur.fetchone())


# ---------------------------------------------------------------------------
# 12. update_approval
# ---------------------------------------------------------------------------

def update_approval(
    conn: sqlite3.Connection,
    approval_id: str,
    *,
    decided_by: str,
    decided_at: str | None = None,
) -> dict[str, Any] | None:
    """
    Set decided_by and decided_at on an approval row.
    Returns the updated row, or None if the row does not exist.
    """
    at = decided_at or _now()
    conn.row_factory = sqlite3.Row
    conn.execute(
        "UPDATE approvals SET decided_by = ?, decided_at = ? WHERE id = ?",
        (decided_by, at, approval_id),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,))
    return _row_to_dict(cur.fetchone())
