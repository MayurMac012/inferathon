"""
Task 6.4 -- Minimum Order Value (MOV) check.

check_mov(route_id, net_total, conn) -> MovResult

Rules (Requirement 6.6):
  - Query the active MOV policy for route_id (type='mov').
  - If no policy found: outcome = OK (no restriction).
  - If net_total < mov_value: outcome = REJECTED, include MOV in explanation.
  - Else: outcome = OK.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass


@dataclass
class MovResult:
    outcome: str    # "OK" | "REJECTED"
    mov_value: float
    net_total: float
    explanation: str


def check_mov(
    route_id: str,
    net_total: float,
    conn: sqlite3.Connection,
) -> MovResult:
    conn.row_factory = sqlite3.Row

    row = conn.execute(
        "SELECT params_json FROM policies WHERE route_id = ? AND type = 'mov' AND active = 1 "
        "ORDER BY rowid DESC LIMIT 1",
        (route_id,),
    ).fetchone()

    if row is None:
        return MovResult(
            outcome="OK",
            mov_value=0.0,
            net_total=net_total,
            explanation="No MOV policy found for this route.",
        )

    try:
        params = json.loads(row["params_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        params = {}

    mov_value = float(params.get("mov", params.get("min_order_value", 0.0)))

    if net_total < mov_value:
        return MovResult(
            outcome="REJECTED",
            mov_value=mov_value,
            net_total=net_total,
            explanation=(
                f"Order total {net_total:.2f} is below minimum order value "
                f"{mov_value:.2f} for route '{route_id}'."
            ),
        )

    return MovResult(
        outcome="OK",
        mov_value=mov_value,
        net_total=net_total,
        explanation=f"MOV met: {net_total:.2f} >= {mov_value:.2f}.",
    )
