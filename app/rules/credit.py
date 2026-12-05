"""
Task 6.3 -- Buyer credit check.

check_credit(buyer_id, net_total, conn) -> CreditResult

Rules (Requirements 6.3, 6.4, 6.5):
  - Sum all unpaid ledger entries for buyer → outstanding_balance.
  - Any entry where due_date < today AND paid_at IS NULL → overdue.
  - If any overdue entry > 30 days: outcome = PENDING_APPROVAL, reason = CREDIT_OVERDUE.
  - If outstanding_balance + net_total > credit_limit:
      outcome = PENDING_APPROVAL, reason = CREDIT_LIMIT_EXCEEDED.
  - Else: outcome = OK.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone


@dataclass
class CreditResult:
    outcome: str           # "OK" | "PENDING_APPROVAL"
    reason: str | None     # None | "CREDIT_OVERDUE" | "CREDIT_LIMIT_EXCEEDED"
    outstanding_balance: float
    credit_limit: float
    has_overdue: bool
    explanation: str


def _today() -> date:
    return datetime.now(timezone.utc).date()


def compute_outstanding(buyer_id: str, conn: sqlite3.Connection) -> float:
    """Return the sum of unpaid credit_ledger amounts for buyer_id."""
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT amount FROM credit_ledger WHERE buyer_id = ? AND paid_at IS NULL",
        (buyer_id,),
    ).fetchall()
    return sum(float(r["amount"]) for r in rows)


def check_credit(
    buyer_id: str,
    net_total: float,
    conn: sqlite3.Connection,
) -> CreditResult:
    """
    Check credit for buyer_id given the new order's net_total.

    Returns CreditResult with outcome and explanation.
    """
    conn.row_factory = sqlite3.Row

    # Fetch buyer credit limit
    buyer_row = conn.execute(
        "SELECT credit_limit FROM buyers WHERE id = ?", (buyer_id,)
    ).fetchone()
    credit_limit = float(buyer_row["credit_limit"]) if buyer_row else 0.0

    # Outstanding balance (all unpaid entries)
    outstanding_balance = compute_outstanding(buyer_id, conn)

    # Check for overdue entries (unpaid entries whose due_date was > 30 days ago)
    today = _today()
    overdue_rows = conn.execute(
        "SELECT due_date FROM credit_ledger WHERE buyer_id = ? AND paid_at IS NULL",
        (buyer_id,),
    ).fetchall()

    has_overdue = False
    for row in overdue_rows:
        try:
            due = date.fromisoformat(str(row["due_date"])[:10])
            if (today - due).days > 30:
                has_overdue = True
                break
        except (ValueError, TypeError):
            pass

    if has_overdue:
        return CreditResult(
            outcome="PENDING_APPROVAL",
            reason="CREDIT_OVERDUE",
            outstanding_balance=outstanding_balance,
            credit_limit=credit_limit,
            has_overdue=True,
            explanation=(
                f"Buyer has overdue balance (> 30 days unpaid). "
                f"Outstanding: {outstanding_balance:.2f}, limit: {credit_limit:.2f}."
            ),
        )

    if outstanding_balance + net_total > credit_limit:
        return CreditResult(
            outcome="PENDING_APPROVAL",
            reason="CREDIT_LIMIT_EXCEEDED",
            outstanding_balance=outstanding_balance,
            credit_limit=credit_limit,
            has_overdue=False,
            explanation=(
                f"Outstanding {outstanding_balance:.2f} + order {net_total:.2f} "
                f"= {outstanding_balance + net_total:.2f} exceeds limit {credit_limit:.2f}."
            ),
        )

    return CreditResult(
        outcome="OK",
        reason=None,
        outstanding_balance=outstanding_balance,
        credit_limit=credit_limit,
        has_overdue=False,
        explanation=(
            f"Credit OK. Outstanding: {outstanding_balance:.2f}, "
            f"limit: {credit_limit:.2f}, new order: {net_total:.2f}."
        ),
    )
