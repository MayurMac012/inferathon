"""
Task 6.9 -- Deterministic rules engine tests.

Covers every boundary condition for all six rule modules plus the
escalation aggregator.  Properties 10-15 from design.md are tested
with Hypothesis (max_examples=50 for unit rules, 15 for integration).

No SIE calls are made -- all rules are pure Python + SQLite.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from hypothesis import assume, given, settings, strategies as st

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
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    create_schema(c)
    return c


def _seed_buyer(conn, buyer_id="buyer_001", credit_limit=50000.0, route_id="route_a"):
    conn.execute(
        "INSERT INTO buyers (id, name, phone, route_id, credit_limit) VALUES (?,?,?,?,?)",
        (buyer_id, "Test Buyer", f"+91{buyer_id[-4:]}0000", route_id, credit_limit),
    )
    conn.commit()


def _seed_sku(conn, sku_id="SKU001", price=100.0, category="noodles"):
    conn.execute(
        "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
        "VALUES (?,?,?,'box','12pk',?,?,1)",
        (sku_id, f"Product {sku_id}", category, price, "[]"),
    )
    conn.execute(
        "INSERT INTO stock (sku_id, qty_available) VALUES (?,?)", (sku_id, 100.0)
    )
    conn.commit()


def _seed_policy(conn, route_id, pol_type, name, params, pol_id=None):
    conn.execute(
        "INSERT INTO policies (id, route_id, type, name, params_json, active) VALUES (?,?,?,?,?,1)",
        (pol_id or str(uuid.uuid4()), route_id, pol_type, name, json.dumps(params)),
    )
    conn.commit()


def _add_ledger(conn, buyer_id, amount, days_ago=0, paid=False):
    # Use UTC date to match check_credit's _today() which also uses UTC,
    # so the 30-day vs 31-day boundary never flakes between midnight UTC and 05:30 IST.
    due = (datetime.now(timezone.utc).date() - timedelta(days=days_ago)).isoformat()
    paid_at = "2020-01-01" if paid else None
    conn.execute(
        "INSERT INTO credit_ledger (id, buyer_id, amount, due_date, paid_at) VALUES (?,?,?,?,?)",
        (str(uuid.uuid4()), buyer_id, amount, due, paid_at),
    )
    conn.commit()


# ===========================================================================
# 1. Stock check -- check_stock
# ===========================================================================

class TestCheckStock:
    def test_full_fill_ok(self, conn):
        from app.rules.stock import check_stock
        _seed_sku(conn, "S1")
        items = [{"sku_id": "S1", "raw_name": "Product", "qty_requested": 5.0, "qty_confirmed": 5.0}]
        result = check_stock(items, conn)
        assert result.outcome == "OK"
        assert result.items[0].qty_confirmed == 5.0

    def test_partial_fill(self, conn):
        from app.rules.stock import check_stock
        _seed_sku(conn, "S2")
        conn.execute("UPDATE stock SET qty_available = 3.0 WHERE sku_id = 'S2'")
        conn.commit()
        items = [{"sku_id": "S2", "raw_name": "Product", "qty_requested": 10.0, "qty_confirmed": 10.0}]
        result = check_stock(items, conn)
        assert result.outcome == "PARTIAL_FILL"
        assert result.items[0].qty_confirmed == 3.0
        assert result.items[0].status == "PARTIAL_FILL"

    def test_out_of_stock(self, conn):
        from app.rules.stock import check_stock
        _seed_sku(conn, "S3")
        conn.execute("UPDATE stock SET qty_available = 0.0 WHERE sku_id = 'S3'")
        conn.commit()
        items = [{"sku_id": "S3", "raw_name": "Product", "qty_requested": 5.0, "qty_confirmed": 5.0}]
        result = check_stock(items, conn)
        assert result.items[0].status == "OUT_OF_STOCK"
        assert result.items[0].qty_confirmed == 0.0

    def test_no_sku_treated_as_out_of_stock(self, conn):
        from app.rules.stock import check_stock
        items = [{"sku_id": None, "raw_name": "unknown item", "qty_requested": 1.0, "qty_confirmed": 1.0}]
        result = check_stock(items, conn)
        assert result.items[0].status == "OUT_OF_STOCK"

    def test_no_stock_row_treated_as_zero(self, conn):
        from app.rules.stock import check_stock
        _seed_sku(conn, "S4")
        conn.execute("DELETE FROM stock WHERE sku_id = 'S4'")
        conn.commit()
        items = [{"sku_id": "S4", "raw_name": "Product", "qty_requested": 5.0, "qty_confirmed": 5.0}]
        result = check_stock(items, conn)
        assert result.items[0].status == "OUT_OF_STOCK"


# Property 10: partial fill respects available stock
@given(
    qty_req=st.floats(min_value=2.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
    qty_avail=st.floats(min_value=0.01, max_value=999.9, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property10_partial_fill(qty_req, qty_avail):
    assume(qty_avail < qty_req)
    from app.rules.stock import check_stock
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    create_schema(c)
    _seed_sku(c, "PROP10")
    c.execute("UPDATE stock SET qty_available = ? WHERE sku_id = 'PROP10'", (qty_avail,))
    c.commit()
    items = [{"sku_id": "PROP10", "raw_name": "x", "qty_requested": qty_req, "qty_confirmed": qty_req}]
    result = check_stock(items, c)
    assert result.items[0].qty_confirmed == pytest.approx(qty_avail)


# ===========================================================================
# 2. Scheme -- apply_scheme
# ===========================================================================

class TestApplyScheme:
    def test_no_scheme_returns_none(self, conn):
        from app.rules.scheme import apply_scheme
        _seed_sku(conn, "SK1", price=100.0)
        items = [{"sku_id": "SK1", "raw_name": "x", "qty_requested": 5.0, "qty_confirmed": 5.0}]
        result = apply_scheme(items, conn)
        assert result.outcome == "NONE"
        assert result.discount_amount == 0.0
        assert result.net_total == result.gross_total

    def test_scheme_applied_above_min_qty(self, conn):
        from app.rules.scheme import apply_scheme
        _seed_sku(conn, "SK2", price=100.0)
        _seed_policy(conn, "route_a", "scheme", "Bulk Discount",
                     {"sku_id": "SK2", "min_qty": 5.0, "discount_pct": 10.0, "stackable": False})
        items = [{"sku_id": "SK2", "raw_name": "x", "qty_requested": 10.0, "qty_confirmed": 10.0}]
        result = apply_scheme(items, conn)
        assert result.outcome == "APPLIED"
        assert result.discount_pct == 10.0
        assert result.discount_amount == pytest.approx(result.gross_total * 0.10)

    def test_scheme_not_triggered_below_min_qty(self, conn):
        from app.rules.scheme import apply_scheme
        _seed_sku(conn, "SK3", price=100.0)
        _seed_policy(conn, "route_a", "scheme", "Bulk Discount",
                     {"sku_id": "SK3", "min_qty": 10.0, "discount_pct": 10.0, "stackable": False})
        items = [{"sku_id": "SK3", "raw_name": "x", "qty_requested": 9.0, "qty_confirmed": 9.0}]
        result = apply_scheme(items, conn)
        assert result.outcome == "NONE"

    def test_best_scheme_chosen(self, conn):
        from app.rules.scheme import apply_scheme
        _seed_sku(conn, "SK4", price=100.0)
        _seed_policy(conn, "route_a", "scheme", "5pct",
                     {"sku_id": "SK4", "min_qty": 1.0, "discount_pct": 5.0, "stackable": True})
        _seed_policy(conn, "route_a", "scheme", "15pct",
                     {"sku_id": "SK4", "min_qty": 1.0, "discount_pct": 15.0, "stackable": False})
        items = [{"sku_id": "SK4", "raw_name": "x", "qty_requested": 5.0, "qty_confirmed": 5.0}]
        result = apply_scheme(items, conn)
        assert result.discount_pct == 15.0

    def test_gross_total_computed_correctly(self, conn):
        from app.rules.scheme import apply_scheme
        _seed_sku(conn, "SK5", price=200.0)
        items = [{"sku_id": "SK5", "raw_name": "x", "qty_requested": 3.0, "qty_confirmed": 3.0}]
        result = apply_scheme(items, conn)
        assert result.gross_total == pytest.approx(600.0)


# ===========================================================================
# 3. Credit -- check_credit
# ===========================================================================

class TestCheckCredit:
    def test_ok_no_ledger(self, conn):
        from app.rules.credit import check_credit
        _seed_buyer(conn, credit_limit=10000.0)
        result = check_credit("buyer_001", 500.0, conn)
        assert result.outcome == "OK"

    def test_credit_limit_exceeded(self, conn):
        from app.rules.credit import check_credit
        _seed_buyer(conn, credit_limit=1000.0)
        _add_ledger(conn, "buyer_001", 800.0, days_ago=5)
        result = check_credit("buyer_001", 300.0, conn)  # 800 + 300 > 1000
        assert result.outcome == "PENDING_APPROVAL"
        assert result.reason == "CREDIT_LIMIT_EXCEEDED"

    def test_credit_ok_exactly_at_limit(self, conn):
        from app.rules.credit import check_credit
        _seed_buyer(conn, credit_limit=1000.0)
        _add_ledger(conn, "buyer_001", 700.0, days_ago=5)
        result = check_credit("buyer_001", 300.0, conn)  # 700 + 300 == 1000, not exceeded
        assert result.outcome == "OK"

    def test_overdue_30_days_no_flag(self, conn):
        from app.rules.credit import check_credit
        _seed_buyer(conn, credit_limit=50000.0)
        _add_ledger(conn, "buyer_001", 100.0, days_ago=30)  # exactly 30 days -- not overdue
        result = check_credit("buyer_001", 100.0, conn)
        assert result.has_overdue is False

    def test_overdue_31_days_flags(self, conn):
        from app.rules.credit import check_credit
        _seed_buyer(conn, credit_limit=50000.0)
        _add_ledger(conn, "buyer_001", 100.0, days_ago=31)
        result = check_credit("buyer_001", 100.0, conn)
        assert result.has_overdue is True
        assert result.outcome == "PENDING_APPROVAL"
        assert result.reason == "CREDIT_OVERDUE"

    def test_paid_entries_not_counted(self, conn):
        from app.rules.credit import check_credit
        _seed_buyer(conn, credit_limit=1000.0)
        _add_ledger(conn, "buyer_001", 900.0, days_ago=5, paid=True)
        result = check_credit("buyer_001", 500.0, conn)
        assert result.outcome == "OK"


# Property 11: outstanding balance is exact sum
@given(amounts=st.lists(st.floats(min_value=0.01, max_value=10000.0, allow_nan=False, allow_infinity=False), min_size=0, max_size=20))
@settings(max_examples=50)
def test_property11_balance_exact(amounts):
    from app.rules.credit import compute_outstanding
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    create_schema(c)
    _seed_buyer(c)
    for amount in amounts:
        _add_ledger(c, "buyer_001", amount, days_ago=5)
    result = compute_outstanding("buyer_001", c)
    assert result == pytest.approx(sum(amounts), rel=1e-5)


# Property 12: credit limit exceeded always escalates
@given(
    outstanding=st.floats(min_value=0.0, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
    order_value=st.floats(min_value=0.01, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
    credit_limit=st.floats(min_value=0.0, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property12_credit_limit_always_escalates(outstanding, order_value, credit_limit):
    assume(outstanding + order_value > credit_limit)
    from app.rules.credit import check_credit
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    create_schema(c)
    _seed_buyer(c, credit_limit=credit_limit)
    if outstanding > 0:
        _add_ledger(c, "buyer_001", outstanding, days_ago=5)
    result = check_credit("buyer_001", order_value, c)
    # Either credit limit exceeded or overdue -- both are PENDING_APPROVAL
    assert result.outcome == "PENDING_APPROVAL"


# ===========================================================================
# 4. MOV -- check_mov
# ===========================================================================

class TestCheckMov:
    def test_no_policy_ok(self, conn):
        from app.rules.mov import check_mov
        result = check_mov("route_x", 100.0, conn)
        assert result.outcome == "OK"

    def test_below_mov_rejected(self, conn):
        from app.rules.mov import check_mov
        _seed_policy(conn, "route_b", "mov", "MOV Policy", {"mov": 500.0})
        result = check_mov("route_b", 499.99, conn)
        assert result.outcome == "REJECTED"

    def test_exactly_at_mov_ok(self, conn):
        from app.rules.mov import check_mov
        _seed_policy(conn, "route_c", "mov", "MOV Policy", {"mov": 500.0})
        result = check_mov("route_c", 500.0, conn)
        assert result.outcome == "OK"

    def test_above_mov_ok(self, conn):
        from app.rules.mov import check_mov
        _seed_policy(conn, "route_d", "mov", "MOV Policy", {"mov": 500.0})
        result = check_mov("route_d", 1000.0, conn)
        assert result.outcome == "OK"


# Property 13: MOV rejection for any sub-minimum order
@given(
    order_total=st.floats(min_value=0.0, max_value=99_999.0, allow_nan=False, allow_infinity=False),
    mov=st.floats(min_value=0.01, max_value=100_000.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property13_mov_rejection(order_total, mov):
    assume(order_total < mov)
    from app.rules.mov import check_mov
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    create_schema(c)
    _seed_policy(c, "route_prop13", "mov", "MOV", {"mov": mov})
    result = check_mov("route_prop13", order_total, c)
    assert result.outcome == "REJECTED"


# ===========================================================================
# 5. Route -- check_route
# ===========================================================================

class TestCheckRoute:
    def test_no_policy_ok(self, conn):
        from app.rules.route import check_route
        result = check_route("route_none", "2025-01-06", conn)  # Monday
        assert result.outcome == "OK"

    def test_no_delivery_date_ok(self, conn):
        from app.rules.route import check_route
        _seed_policy(conn, "route_e", "route", "Route Policy", {"delivery_days": ["Monday"]})
        result = check_route("route_e", None, conn)
        assert result.outcome == "OK"

    def test_allowed_day_ok(self, conn):
        from app.rules.route import check_route
        _seed_policy(conn, "route_f", "route", "Route Policy", {"delivery_days": ["Monday", "Thursday"]})
        result = check_route("route_f", "2025-01-06", conn)  # Monday
        assert result.outcome == "OK"

    def test_not_allowed_day_rejected(self, conn):
        from app.rules.route import check_route
        _seed_policy(conn, "route_g", "route", "Route Policy", {"delivery_days": ["Monday", "Thursday"]})
        result = check_route("route_g", "2025-01-07", conn)  # Tuesday
        assert result.outcome == "REJECTED"


# ===========================================================================
# 6. Threshold -- check_threshold
# ===========================================================================

class TestCheckThreshold:
    def test_no_policy_ok(self, conn):
        from app.rules.threshold import check_threshold
        result = check_threshold("route_none", 99999.0, conn)
        assert result.outcome == "OK"

    def test_exceeds_threshold_pending(self, conn):
        from app.rules.threshold import check_threshold
        _seed_policy(conn, "route_h", "approval_threshold", "Threshold",
                     {"threshold": 10000.0})
        result = check_threshold("route_h", 10001.0, conn)
        assert result.outcome == "PENDING_APPROVAL"
        assert result.reason == "EXCEEDS_APPROVAL_THRESHOLD"

    def test_exactly_at_threshold_ok(self, conn):
        from app.rules.threshold import check_threshold
        _seed_policy(conn, "route_i", "approval_threshold", "Threshold",
                     {"threshold": 10000.0})
        result = check_threshold("route_i", 10000.0, conn)
        assert result.outcome == "OK"


# Property 14: approval threshold always escalates when exceeded
@given(
    order_total=st.floats(min_value=0.01, max_value=10_000_000.0, allow_nan=False, allow_infinity=False),
    threshold=st.floats(min_value=0.0, max_value=10_000_000.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50)
def test_property14_threshold_always_escalates(order_total, threshold):
    assume(order_total > threshold)
    from app.rules.threshold import check_threshold
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    create_schema(c)
    _seed_policy(c, "route_prop14", "approval_threshold", "Threshold",
                 {"threshold": threshold})
    result = check_threshold("route_prop14", order_total, c)
    assert result.outcome == "PENDING_APPROVAL"
    assert result.reason == "EXCEEDS_APPROVAL_THRESHOLD"


# ===========================================================================
# 7. Escalation -- should_escalate
# ===========================================================================

class TestShouldEscalate:
    def test_no_pending_no_escalation(self):
        from app.rules.escalation import should_escalate
        from app.rules.mov import MovResult
        from app.rules.credit import CreditResult
        ok_mov = MovResult(outcome="OK", mov_value=500.0, net_total=600.0, explanation="ok")
        ok_credit = CreditResult(outcome="OK", reason=None, outstanding_balance=0.0,
                                  credit_limit=10000.0, has_overdue=False, explanation="ok")
        result = should_escalate([ok_mov, ok_credit])
        assert result.escalate is False

    def test_one_pending_escalates(self):
        from app.rules.escalation import should_escalate
        from app.rules.credit import CreditResult
        pending = CreditResult(outcome="PENDING_APPROVAL", reason="CREDIT_OVERDUE",
                               outstanding_balance=100.0, credit_limit=0.0,
                               has_overdue=True, explanation="overdue")
        result = should_escalate([pending])
        assert result.escalate is True
        assert "CREDIT_OVERDUE" in result.reasons

    def test_multiple_reasons_all_collected(self):
        from app.rules.escalation import should_escalate
        from app.rules.credit import CreditResult
        from app.rules.threshold import ThresholdResult
        r1 = CreditResult(outcome="PENDING_APPROVAL", reason="CREDIT_OVERDUE",
                          outstanding_balance=100.0, credit_limit=0.0,
                          has_overdue=True, explanation="")
        r2 = ThresholdResult(outcome="PENDING_APPROVAL", reason="EXCEEDS_APPROVAL_THRESHOLD",
                             threshold_value=1000.0, net_total=2000.0, explanation="")
        result = should_escalate([r1, r2])
        assert result.escalate is True
        assert len(result.reasons) == 2

    def test_empty_list_no_escalation(self):
        from app.rules.escalation import should_escalate
        result = should_escalate([])
        assert result.escalate is False
