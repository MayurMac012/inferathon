"""
Task 6.1 -- Stock check and partial-fill logic.

check_stock(order_items, conn) -> StockResult

Rules (Requirements 6.1, 6.2):
  - qty_confirmed = min(qty_requested, qty_available)
  - If qty_available == 0: status = OUT_OF_STOCK, qty_confirmed = 0
  - If qty_available < qty_requested: status = PARTIAL_FILL
  - If qty_available >= qty_requested: status = OK

No stock row means treat available as 0 (OUT_OF_STOCK).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StockLineResult:
    raw_name: str
    sku_id: str | None
    qty_requested: float
    qty_confirmed: float
    qty_available: float
    status: str          # "OK" | "PARTIAL_FILL" | "OUT_OF_STOCK"
    explanation: str


@dataclass
class StockResult:
    outcome: str                              # "OK" | "PARTIAL_FILL" | "OUT_OF_STOCK"
    items: list[StockLineResult] = field(default_factory=list)
    explanation: str = ""


def check_stock(
    order_items: list[dict[str, Any]],
    conn: sqlite3.Connection,
) -> StockResult:
    """
    Check and partial-fill each order item against the stock table.

    Parameters
    ----------
    order_items : list of dicts with keys: sku_id, raw_name, qty_requested, qty_confirmed
    conn        : active SQLite connection

    Returns
    -------
    StockResult with per-line results and overall outcome.
    """
    conn.row_factory = sqlite3.Row
    line_results: list[StockLineResult] = []
    any_out_of_stock = False
    any_partial = False

    for item in order_items:
        sku_id = item.get("sku_id")
        raw_name = item.get("raw_name", "")
        qty_requested = float(item.get("qty_requested", 0.0))

        if sku_id is None:
            # No SKU matched — treat as unavailable
            line_results.append(StockLineResult(
                raw_name=raw_name,
                sku_id=None,
                qty_requested=qty_requested,
                qty_confirmed=0.0,
                qty_available=0.0,
                status="OUT_OF_STOCK",
                explanation=f"'{raw_name}' has no matched SKU; cannot check stock.",
            ))
            any_out_of_stock = True
            continue

        row = conn.execute(
            "SELECT qty_available FROM stock WHERE sku_id = ?", (sku_id,)
        ).fetchone()

        qty_available = float(row["qty_available"]) if row else 0.0

        if qty_available == 0.0:
            status = "OUT_OF_STOCK"
            qty_confirmed = 0.0
            explanation = f"SKU {sku_id} is out of stock."
            any_out_of_stock = True
        elif qty_available < qty_requested:
            status = "PARTIAL_FILL"
            qty_confirmed = qty_available
            explanation = (
                f"Only {qty_available} units available for SKU {sku_id}; "
                f"requested {qty_requested}. Order partially filled."
            )
            any_partial = True
        else:
            status = "OK"
            qty_confirmed = qty_requested
            explanation = f"SKU {sku_id}: {qty_confirmed} units confirmed."

        line_results.append(StockLineResult(
            raw_name=raw_name,
            sku_id=sku_id,
            qty_requested=qty_requested,
            qty_confirmed=qty_confirmed,
            qty_available=qty_available,
            status=status,
            explanation=explanation,
        ))

    # Overall outcome
    if any_out_of_stock and all(r.qty_confirmed == 0.0 for r in line_results):
        overall = "OUT_OF_STOCK"
        summary = "All items are out of stock."
    elif any_out_of_stock or any_partial:
        overall = "PARTIAL_FILL"
        summary = "One or more items were partially filled or out of stock."
    else:
        overall = "OK"
        summary = "All items confirmed at requested quantities."

    return StockResult(outcome=overall, items=line_results, explanation=summary)
