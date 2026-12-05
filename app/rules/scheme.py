"""
Task 6.2 -- Volume/scheme discount calculation.

apply_scheme(order_items, conn) -> SchemeResult

Rules (Requirements 6.9, 6.10):
  - Query all active policies with type='scheme'.
  - Each scheme's params_json contains:
      {"sku_id": str|null, "category": str|null,
       "min_qty": float, "min_qty_unit": str,
       "discount_pct": float, "stackable": bool}
  - A scheme qualifies if:
      (a) scheme.sku_id matches an item's sku_id  OR
      (b) scheme.category matches an item's category (looked up from catalog)  OR
      (c) scheme.sku_id IS NULL AND scheme.category IS NULL (order-level discount)
      AND confirmed qty >= min_qty.
  - Pick the qualifying scheme with the highest discount_pct.
  - If the best scheme has stackable=false, apply only that scheme.
  - discount_amount = gross_total * (discount_pct / 100)
  - net_total = gross_total - discount_amount
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any


@dataclass
class SchemeResult:
    outcome: str           # "APPLIED" | "NONE"
    scheme_name: str | None
    discount_pct: float
    discount_amount: float
    gross_total: float
    net_total: float
    explanation: str


def _compute_gross(order_items: list[dict[str, Any]], conn: sqlite3.Connection) -> float:
    """Sum price_per_unit * qty_confirmed for all items with a known sku_id."""
    conn.row_factory = sqlite3.Row
    total = 0.0
    for item in order_items:
        sku_id = item.get("sku_id")
        qty = float(item.get("qty_confirmed", item.get("qty_requested", 0.0)))
        if sku_id:
            row = conn.execute(
                "SELECT price_per_unit FROM catalog WHERE id = ?", (sku_id,)
            ).fetchone()
            if row:
                total += float(row["price_per_unit"]) * qty
    return total


def apply_scheme(
    order_items: list[dict[str, Any]],
    conn: sqlite3.Connection,
    route_id: str = "",
) -> SchemeResult:
    """
    Evaluate all active scheme policies and apply the best qualifying discount.

    Parameters
    ----------
    order_items : list of dicts (sku_id, qty_confirmed, raw_name, ...)
    conn        : active SQLite connection
    route_id    : buyer's route_id (used to scope scheme lookup; pass "" to match all)
    """
    gross_total = _compute_gross(order_items, conn)
    conn.row_factory = sqlite3.Row

    # Fetch all active scheme policies
    schemes = conn.execute(
        "SELECT * FROM policies WHERE type = 'scheme' AND active = 1"
    ).fetchall()

    # Build a map of sku_id -> category for quick lookup
    sku_categories: dict[str, str] = {}
    for item in order_items:
        sku_id = item.get("sku_id")
        if sku_id and sku_id not in sku_categories:
            row = conn.execute(
                "SELECT category FROM catalog WHERE id = ?", (sku_id,)
            ).fetchone()
            if row:
                sku_categories[sku_id] = row["category"]

    qualifying: list[dict[str, Any]] = []

    for scheme_row in schemes:
        try:
            params = json.loads(scheme_row["params_json"] or "{}")
        except (json.JSONDecodeError, TypeError):
            params = {}

        scheme_sku = params.get("sku_id")
        scheme_cat = params.get("category")
        min_qty = float(params.get("min_qty", 0.0))
        discount_pct = float(params.get("discount_pct", 0.0))
        stackable = bool(params.get("stackable", True))

        # Check if any item qualifies this scheme
        qualifies = False
        for item in order_items:
            sku_id = item.get("sku_id")
            qty_confirmed = float(item.get("qty_confirmed", item.get("qty_requested", 0.0)))
            category = sku_categories.get(sku_id or "", "")

            sku_match = (scheme_sku is None) or (sku_id == scheme_sku)
            cat_match = (scheme_cat is None) or (category == scheme_cat)
            qty_ok = qty_confirmed >= min_qty

            if sku_match and cat_match and qty_ok:
                qualifies = True
                break

        if qualifies:
            qualifying.append({
                "name": scheme_row["name"],
                "discount_pct": discount_pct,
                "stackable": stackable,
                "params": params,
            })

    if not qualifying:
        return SchemeResult(
            outcome="NONE",
            scheme_name=None,
            discount_pct=0.0,
            discount_amount=0.0,
            gross_total=gross_total,
            net_total=gross_total,
            explanation="No qualifying scheme found.",
        )

    # Sort by discount_pct descending
    qualifying.sort(key=lambda s: s["discount_pct"], reverse=True)
    best = qualifying[0]

    discount_pct = best["discount_pct"]
    discount_amount = round(gross_total * discount_pct / 100.0, 2)
    net_total = round(gross_total - discount_amount, 2)

    return SchemeResult(
        outcome="APPLIED",
        scheme_name=best["name"],
        discount_pct=discount_pct,
        discount_amount=discount_amount,
        gross_total=gross_total,
        net_total=net_total,
        explanation=(
            f"Scheme '{best['name']}' applied: {discount_pct}% discount "
            f"= {discount_amount:.2f} off {gross_total:.2f}."
        ),
    )
