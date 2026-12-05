"""
Task 2.4 -- Tests for app/db/schema.py and app/db/repositories.py.

All tests use in-memory SQLite (:memory:) so no files are created on disk.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.schema import create_schema
from app.db import repositories as repo


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def conn() -> sqlite3.Connection:
    """In-memory SQLite connection with schema already applied."""
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    create_schema(c)
    return c


def _seed_buyer(conn: sqlite3.Connection, buyer_id: str = "buyer_001") -> dict[str, Any]:
    conn.execute(
        "INSERT INTO buyers (id, name, phone, route_id, credit_limit) VALUES (?, ?, ?, ?, ?)",
        (buyer_id, "Raju Kirana", "+919876543210", "route_nashik_a", 50000.0),
    )
    conn.commit()
    return repo.get_buyer(conn, buyer_id)  # type: ignore[return-value]


def _seed_conversation(
    conn: sqlite3.Connection, phone: str = "+919876543210"
) -> dict[str, Any]:
    return repo.get_or_create_conversation(conn, phone)


def _seed_sku(conn: sqlite3.Connection, sku_id: str = "SKU001") -> None:
    conn.execute(
        "INSERT INTO catalog (id, name, category, unit, pack_size) VALUES (?, ?, ?, ?, ?)",
        (sku_id, "Maggi Noodles 12pk", "noodles", "box", "12pk"),
    )
    conn.execute(
        "INSERT INTO stock (sku_id, qty_available) VALUES (?, ?)",
        (sku_id, 100.0),
    )
    conn.commit()


# ===========================================================================
# 1. Schema creation
# ===========================================================================

class TestSchemaCreation:
    EXPECTED_TABLES = {
        "buyers", "catalog", "stock", "credit_ledger", "policies",
        "conversations", "messages", "orders", "order_items",
        "approvals", "agent_traces",
    }

    def test_all_11_tables_exist(self, conn: sqlite3.Connection) -> None:
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
        tables = {row[0] for row in cur.fetchall()}
        assert self.EXPECTED_TABLES == tables, (
            f"Missing: {self.EXPECTED_TABLES - tables}, Extra: {tables - self.EXPECTED_TABLES}"
        )

    def test_conversations_has_state_column(self, conn: sqlite3.Connection) -> None:
        cur = conn.execute("PRAGMA table_info(conversations)")
        cols = {row[1] for row in cur.fetchall()}
        assert "state" in cols
        assert "context_json" in cols

    def test_conversations_state_default_idle(self, conn: sqlite3.Connection) -> None:
        _seed_buyer(conn)
        conv = repo.get_or_create_conversation(conn, "+910000000001")
        assert conv["state"] == "IDLE"

    def test_all_indexes_exist(self, conn: sqlite3.Connection) -> None:
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'"
        )
        idx_names = {row[0] for row in cur.fetchall()}
        expected = {
            "idx_messages_conversation_id",
            "idx_messages_message_id",
            "idx_orders_buyer_status",
            "idx_credit_ledger_buyer_paid",
            "idx_order_items_order_id",
            "idx_approvals_order_id",
            "idx_agent_traces_message_id",
        }
        assert expected <= idx_names, f"Missing indexes: {expected - idx_names}"

    def test_idempotent_schema_creation(self, conn: sqlite3.Connection) -> None:
        """Calling create_schema twice must not raise."""
        create_schema(conn)
        create_schema(conn)

    def test_foreign_keys_enabled(self, conn: sqlite3.Connection) -> None:
        cur = conn.execute("PRAGMA foreign_keys")
        assert cur.fetchone()[0] == 1


# ===========================================================================
# 2. FK enforcement
# ===========================================================================

class TestForeignKeys:
    def test_message_requires_valid_conversation(self, conn: sqlite3.Connection) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO messages "
                "(id, conversation_id, message_id, direction, type) "
                "VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), "nonexistent_conv", "msg_x", "inbound", "text"),
            )
            conn.commit()

    def test_order_requires_valid_buyer(self, conn: sqlite3.Connection) -> None:
        _seed_buyer(conn)
        conv = _seed_conversation(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO orders (id, buyer_id, conversation_id) VALUES (?, ?, ?)",
                (str(uuid.uuid4()), "nonexistent_buyer", conv["id"]),
            )
            conn.commit()

    def test_stock_cascades_on_catalog_delete(self, conn: sqlite3.Connection) -> None:
        _seed_sku(conn, "SKU_CASCADE")
        assert repo.get_stock(conn, "SKU_CASCADE") is not None
        conn.execute("DELETE FROM catalog WHERE id = 'SKU_CASCADE'")
        conn.commit()
        assert repo.get_stock(conn, "SKU_CASCADE") is None


# ===========================================================================
# 3. get_or_create_conversation
# ===========================================================================

class TestGetOrCreateConversation:
    def test_creates_new_conversation(self, conn: sqlite3.Connection) -> None:
        conv = repo.get_or_create_conversation(conn, "+911111111111")
        assert conv["buyer_phone"] == "+911111111111"
        assert conv["state"] == "IDLE"
        assert conv["turn_count"] == 0

    def test_returns_existing_on_second_call(self, conn: sqlite3.Connection) -> None:
        c1 = repo.get_or_create_conversation(conn, "+912222222222")
        c2 = repo.get_or_create_conversation(conn, "+912222222222")
        assert c1["id"] == c2["id"]

    def test_different_phones_get_different_rows(self, conn: sqlite3.Connection) -> None:
        c1 = repo.get_or_create_conversation(conn, "+913333333333")
        c2 = repo.get_or_create_conversation(conn, "+914444444444")
        assert c1["id"] != c2["id"]


# ===========================================================================
# 4. save_message
# ===========================================================================

class TestSaveMessage:
    def test_round_trip(self, conn: sqlite3.Connection) -> None:
        conv = _seed_conversation(conn)
        msg = repo.save_message(
            conn,
            conversation_id=conv["id"],
            message_id="wamid_001",
            direction="inbound",
            type_="text",
            body="Maggi 10 box chahiye",
        )
        assert msg["message_id"] == "wamid_001"
        assert msg["body"] == "Maggi 10 box chahiye"
        assert msg["direction"] == "inbound"

    def test_duplicate_message_id_raises(self, conn: sqlite3.Connection) -> None:
        conv = _seed_conversation(conn)
        repo.save_message(
            conn,
            conversation_id=conv["id"],
            message_id="wamid_dup",
            direction="inbound",
            type_="text",
        )
        with pytest.raises(sqlite3.IntegrityError):
            repo.save_message(
                conn,
                conversation_id=conv["id"],
                message_id="wamid_dup",
                direction="inbound",
                type_="text",
            )


# ===========================================================================
# 5. save_order + save_order_items
# ===========================================================================

class TestSaveOrder:
    def test_round_trip(self, conn: sqlite3.Connection) -> None:
        _seed_buyer(conn)
        conv = _seed_conversation(conn)
        order = repo.save_order(
            conn,
            buyer_id="buyer_001",
            conversation_id=conv["id"],
            status="DRAFT",
            gross_total=1500.0,
            net_total=1500.0,
        )
        assert order["status"] == "DRAFT"
        assert order["gross_total"] == 1500.0

    def test_save_order_items_round_trip(self, conn: sqlite3.Connection) -> None:
        _seed_buyer(conn)
        _seed_sku(conn)
        conv = _seed_conversation(conn)
        order = repo.save_order(conn, buyer_id="buyer_001", conversation_id=conv["id"])
        items = repo.save_order_items(
            conn,
            order["id"],
            [
                {
                    "raw_name": "Maggi 12 wala box",
                    "sku_id": "SKU001",
                    "qty_requested": 10.0,
                    "qty_confirmed": 10.0,
                    "confidence": 0.92,
                    "match_decision": "matched",
                },
            ],
        )
        assert len(items) == 1
        assert items[0]["sku_id"] == "SKU001"
        assert items[0]["match_decision"] == "matched"


# ===========================================================================
# 6. save_trace
# ===========================================================================

class TestSaveTrace:
    def test_round_trip(self, conn: sqlite3.Connection) -> None:
        conv = _seed_conversation(conn)
        msg = repo.save_message(
            conn,
            conversation_id=conv["id"],
            message_id="wamid_trace_01",
            direction="inbound",
            type_="text",
        )
        trace_data = json.dumps({"intent": "new_order", "confidence": 0.94})
        trace = repo.save_trace(conn, message_id=msg["id"], trace_json=trace_data)
        assert trace["message_id"] == msg["id"]
        assert json.loads(trace["trace_json"])["intent"] == "new_order"


# ===========================================================================
# 7. get_buyer
# ===========================================================================

class TestGetBuyer:
    def test_returns_buyer(self, conn: sqlite3.Connection) -> None:
        _seed_buyer(conn)
        buyer = repo.get_buyer(conn, "buyer_001")
        assert buyer is not None
        assert buyer["name"] == "Raju Kirana"
        assert buyer["credit_limit"] == 50000.0

    def test_returns_none_for_missing(self, conn: sqlite3.Connection) -> None:
        assert repo.get_buyer(conn, "ghost_buyer") is None


# ===========================================================================
# 8. get_stock
# ===========================================================================

class TestGetStock:
    def test_returns_stock(self, conn: sqlite3.Connection) -> None:
        _seed_sku(conn)
        stock = repo.get_stock(conn, "SKU001")
        assert stock is not None
        assert stock["qty_available"] == 100.0

    def test_returns_none_for_missing(self, conn: sqlite3.Connection) -> None:
        assert repo.get_stock(conn, "GHOST_SKU") is None


# ===========================================================================
# 9. get_credit_ledger
# ===========================================================================

class TestGetCreditLedger:
    def test_returns_all_entries(self, conn: sqlite3.Connection) -> None:
        _seed_buyer(conn)
        for i in range(3):
            conn.execute(
                "INSERT INTO credit_ledger (id, buyer_id, amount, due_date) VALUES (?,?,?,?)",
                (str(uuid.uuid4()), "buyer_001", 500.0 * (i + 1), f"2025-0{i+1}-01"),
            )
        conn.commit()
        ledger = repo.get_credit_ledger(conn, "buyer_001")
        assert len(ledger) == 3

    def test_empty_for_buyer_with_no_entries(self, conn: sqlite3.Connection) -> None:
        _seed_buyer(conn)
        assert repo.get_credit_ledger(conn, "buyer_001") == []


# ===========================================================================
# 10. get_policies
# ===========================================================================

class TestGetPolicies:
    def test_returns_matching_policies(self, conn: sqlite3.Connection) -> None:
        for i, pol_type in enumerate(["mov", "scheme", "approval_threshold"]):
            conn.execute(
                "INSERT INTO policies (id, route_id, type, name) VALUES (?,?,?,?)",
                (str(uuid.uuid4()), "route_nashik_a", pol_type, f"Policy {i}"),
            )
        conn.commit()
        all_pol = repo.get_policies(conn, "route_nashik_a")
        assert len(all_pol) == 3

    def test_filters_by_type(self, conn: sqlite3.Connection) -> None:
        for pol_type in ["mov", "scheme"]:
            conn.execute(
                "INSERT INTO policies (id, route_id, type, name) VALUES (?,?,?,?)",
                (str(uuid.uuid4()), "route_nashik_b", pol_type, pol_type),
            )
        conn.commit()
        schemes = repo.get_policies(conn, "route_nashik_b", type_="scheme")
        assert len(schemes) == 1
        assert schemes[0]["type"] == "scheme"

    def test_excludes_inactive(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO policies (id, route_id, type, name, active) VALUES (?,?,?,?,?)",
            (str(uuid.uuid4()), "route_nashik_c", "mov", "inactive pol", 0),
        )
        conn.commit()
        active = repo.get_policies(conn, "route_nashik_c")
        assert len(active) == 0


# ===========================================================================
# 11 + 12. save_approval / get_approval / update_approval
# ===========================================================================

class TestApprovals:
    def _make_order(self, conn: sqlite3.Connection) -> dict[str, Any]:
        _seed_buyer(conn)
        conv = _seed_conversation(conn)
        return repo.save_order(conn, buyer_id="buyer_001", conversation_id=conv["id"])

    def test_save_and_get_approval(self, conn: sqlite3.Connection) -> None:
        order = self._make_order(conn)
        token = str(uuid.uuid4())
        appr = repo.save_approval(
            conn,
            order_id=order["id"],
            token=token,
            reason="CREDIT_OVERDUE",
            snapshot_json='{"items": []}',
        )
        fetched = repo.get_approval(conn, appr["id"])
        assert fetched is not None
        assert fetched["reason"] == "CREDIT_OVERDUE"
        assert fetched["token"] == token

    def test_update_approval(self, conn: sqlite3.Connection) -> None:
        order = self._make_order(conn)
        appr = repo.save_approval(
            conn, order_id=order["id"], token=str(uuid.uuid4()), reason="EXCEEDS_THRESHOLD"
        )
        updated = repo.update_approval(conn, appr["id"], decided_by="owner@example.com")
        assert updated is not None
        assert updated["decided_by"] == "owner@example.com"
        assert updated["decided_at"] is not None

    def test_get_approval_missing_returns_none(self, conn: sqlite3.Connection) -> None:
        assert repo.get_approval(conn, "ghost_id") is None

    def test_duplicate_token_raises(self, conn: sqlite3.Connection) -> None:
        order = self._make_order(conn)
        token = "same_token"
        repo.save_approval(conn, order_id=order["id"], token=token, reason="A")
        with pytest.raises(sqlite3.IntegrityError):
            repo.save_approval(conn, order_id=order["id"], token=token, reason="B")
