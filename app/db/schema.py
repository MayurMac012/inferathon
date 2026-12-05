"""
Tasks 2.1 + 2.2 -- SQLite DDL: 11 tables, FK constraints, and indexes.

Call create_schema(conn) once at startup. The function also runs
PRAGMA foreign_keys = ON on the given connection.
"""

from __future__ import annotations

import sqlite3

# ---------------------------------------------------------------------------
# DDL — 11 tables
# ---------------------------------------------------------------------------

_DDL = """
PRAGMA foreign_keys = ON;

-- 1. buyers
CREATE TABLE IF NOT EXISTS buyers (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    phone       TEXT NOT NULL UNIQUE,
    route_id    TEXT NOT NULL,
    credit_limit REAL NOT NULL DEFAULT 0.0,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 2. catalog
CREATE TABLE IF NOT EXISTS catalog (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    category        TEXT NOT NULL,
    unit            TEXT NOT NULL,
    pack_size       TEXT NOT NULL,
    price_per_unit  REAL NOT NULL DEFAULT 0.0,
    aliases_json    TEXT NOT NULL DEFAULT '[]',
    active          INTEGER NOT NULL DEFAULT 1
);

-- 3. stock
CREATE TABLE IF NOT EXISTS stock (
    sku_id          TEXT PRIMARY KEY REFERENCES catalog(id) ON DELETE CASCADE,
    qty_available   REAL NOT NULL DEFAULT 0.0,
    qty_reserved    REAL NOT NULL DEFAULT 0.0,
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 4. credit_ledger
CREATE TABLE IF NOT EXISTS credit_ledger (
    id          TEXT PRIMARY KEY,
    buyer_id    TEXT NOT NULL REFERENCES buyers(id) ON DELETE CASCADE,
    amount      REAL NOT NULL,
    due_date    TEXT NOT NULL,
    paid_at     TEXT,
    invoice_ref TEXT
);

-- 5. policies
CREATE TABLE IF NOT EXISTS policies (
    id          TEXT PRIMARY KEY,
    route_id    TEXT NOT NULL,
    type        TEXT NOT NULL,   -- 'mov' | 'scheme' | 'route' | 'approval_threshold'
    name        TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    active      INTEGER NOT NULL DEFAULT 1
);

-- 6. conversations
CREATE TABLE IF NOT EXISTS conversations (
    id                  TEXT PRIMARY KEY,
    buyer_phone         TEXT NOT NULL UNIQUE,
    language            TEXT NOT NULL DEFAULT 'hinglish',
    current_order_id    TEXT,
    state               TEXT NOT NULL DEFAULT 'IDLE',
    context_json        TEXT,
    turn_count          INTEGER NOT NULL DEFAULT 0,
    escalated           INTEGER NOT NULL DEFAULT 0,
    updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 7. messages
CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id      TEXT NOT NULL UNIQUE,
    direction       TEXT NOT NULL,   -- 'inbound' | 'outbound'
    type            TEXT NOT NULL,   -- 'text' | 'audio' | 'image' | 'document'
    body            TEXT,
    media_ref       TEXT,
    raw_payload     TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 8. orders
CREATE TABLE IF NOT EXISTS orders (
    id                  TEXT PRIMARY KEY,
    buyer_id            TEXT NOT NULL REFERENCES buyers(id) ON DELETE RESTRICT,
    conversation_id     TEXT NOT NULL REFERENCES conversations(id) ON DELETE RESTRICT,
    status              TEXT NOT NULL DEFAULT 'DRAFT',
    gross_total         REAL NOT NULL DEFAULT 0.0,
    discount_amount     REAL NOT NULL DEFAULT 0.0,
    net_total           REAL NOT NULL DEFAULT 0.0,
    scheme_name         TEXT,
    result_json         TEXT,
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 9. order_items
CREATE TABLE IF NOT EXISTS order_items (
    id              TEXT PRIMARY KEY,
    order_id        TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    raw_name        TEXT NOT NULL,
    sku_id          TEXT REFERENCES catalog(id) ON DELETE SET NULL,
    qty_requested   REAL NOT NULL DEFAULT 0.0,
    qty_confirmed   REAL NOT NULL DEFAULT 0.0,
    unit            TEXT,
    pack_size       TEXT,
    confidence      REAL,
    match_decision  TEXT,   -- 'matched' | 'ambiguous' | 'no_match'
    status          TEXT NOT NULL DEFAULT 'PENDING'
);

-- 10. approvals
CREATE TABLE IF NOT EXISTS approvals (
    id              TEXT PRIMARY KEY,
    order_id        TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    token           TEXT NOT NULL UNIQUE,
    reason          TEXT NOT NULL,
    snapshot_json   TEXT,
    decided_by      TEXT,
    decided_at      TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 11. agent_traces
CREATE TABLE IF NOT EXISTS agent_traces (
    id          TEXT PRIMARY KEY,
    message_id  TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    order_id    TEXT REFERENCES orders(id) ON DELETE SET NULL,
    trace_json  TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
"""

# ---------------------------------------------------------------------------
# Indexes (task 2.2)
# ---------------------------------------------------------------------------

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_messages_conversation_id
    ON messages(conversation_id);

CREATE INDEX IF NOT EXISTS idx_messages_message_id
    ON messages(message_id);

CREATE INDEX IF NOT EXISTS idx_orders_buyer_status
    ON orders(buyer_id, status);

CREATE INDEX IF NOT EXISTS idx_credit_ledger_buyer_paid
    ON credit_ledger(buyer_id, paid_at);

CREATE INDEX IF NOT EXISTS idx_order_items_order_id
    ON order_items(order_id);

CREATE INDEX IF NOT EXISTS idx_approvals_order_id
    ON approvals(order_id);

CREATE INDEX IF NOT EXISTS idx_agent_traces_message_id
    ON agent_traces(message_id);
"""


def create_schema(conn: sqlite3.Connection) -> None:
    """
    Execute the full DDL (tables + indexes) on *conn*.
    Also enables FK enforcement for the connection lifetime.
    Safe to call multiple times — all statements are CREATE IF NOT EXISTS.
    """
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_DDL)
    conn.executescript(_INDEXES)
    conn.commit()
