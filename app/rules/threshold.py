"""
Task 6.6 -- Approval threshold check.

check_threshold(route_id, net_total, conn) -> ThresholdResult

Rules (Requirement 6.8):
  - Query the active approval_threshold policy for route_id.
  - If net_total > threshold: outcome = PENDING_APPROVAL, reason = EXCEEDS_APPROVAL_THRESHOLD.
  - Else: outcome = OK.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass


@dataclass
class ThresholdResult:
    outcome: str    # "OK" | "PENDING_APPROVAL"
    reason: str | None
    threshold_value: float
    net_total: float
    explanation: str


def check_threshold(
    route_id: str,
    net_total: float,
    conn: sqlite3.Connection,
) -> ThresholdResult:
    conn.row_factory = sqlite3.Row

    row = conn.execute(
        "SELECT params_json FROM policies WHERE route_id = ? "
        "AND type = 'approval_threshold' AND active = 1 "
        "ORDER BY rowid DESC LIMIT 1",
        (route_id,),
    ).fetchone()

    if row is None:
        return ThresholdResult(
            outcome="OK",
            reason=None,
            threshold_value=0.0,
            net_total=net_total,
            explanation="No approval threshold policy for this route.",
        )

    try:
        params = json.loads(row["params_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        params = {}

    threshold_value = float(params.get("threshold", params.get("approval_threshold", 0.0)))

    if net_total > threshold_value:
        return ThresholdResult(
            outcome="PENDING_APPROVAL",
            reason="EXCEEDS_APPROVAL_THRESHOLD",
            threshold_value=threshold_value,
            net_total=net_total,
            explanation=(
                f"Order total {net_total:.2f} exceeds approval threshold "
                f"{threshold_value:.2f} for route '{route_id}'."
            ),
        )

    return ThresholdResult(
        outcome="OK",
        reason=None,
        threshold_value=threshold_value,
        net_total=net_total,
        explanation=f"Order total {net_total:.2f} within threshold {threshold_value:.2f}.",
    )
