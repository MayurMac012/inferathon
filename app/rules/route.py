"""
Task 6.5 -- Delivery route and schedule check.

check_route(route_id, delivery_date, conn) -> RouteResult

Rules (Requirement 6.7):
  - Query the active route policy for route_id (type='route').
  - params_json["delivery_days"] is a list of weekday names or numbers
    (e.g. ["Monday", "Wednesday"] or [0, 2]).
  - If no policy found: outcome = OK (no restriction).
  - If delivery_date is None: outcome = OK (no date requested).
  - If delivery_date's weekday is not in allowed days: outcome = REJECTED.
  - Else: outcome = OK.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass
class RouteResult:
    outcome: str    # "OK" | "REJECTED"
    route_id: str
    delivery_date: str | None
    allowed_days: list[str]
    explanation: str


def _parse_allowed_days(raw: list) -> list[str]:
    """Normalise delivery_days to a list of capitalised weekday names."""
    result = []
    for d in raw:
        if isinstance(d, int) and 0 <= d <= 6:
            result.append(WEEKDAY_NAMES[d])
        elif isinstance(d, str) and d.capitalize() in WEEKDAY_NAMES:
            result.append(d.capitalize())
    return result


def check_route(
    route_id: str,
    delivery_date: str | None,
    conn: sqlite3.Connection,
) -> RouteResult:
    conn.row_factory = sqlite3.Row

    row = conn.execute(
        "SELECT params_json FROM policies WHERE route_id = ? AND type = 'route' AND active = 1 "
        "ORDER BY rowid DESC LIMIT 1",
        (route_id,),
    ).fetchone()

    if row is None or delivery_date is None:
        return RouteResult(
            outcome="OK",
            route_id=route_id,
            delivery_date=delivery_date,
            allowed_days=[],
            explanation="No route restriction applies.",
        )

    try:
        params = json.loads(row["params_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        params = {}

    raw_days = params.get("delivery_days", [])
    allowed_days = _parse_allowed_days(raw_days)

    if not allowed_days:
        return RouteResult(
            outcome="OK",
            route_id=route_id,
            delivery_date=delivery_date,
            allowed_days=[],
            explanation="Route policy has no delivery-day restriction.",
        )

    try:
        d = date.fromisoformat(str(delivery_date)[:10])
        day_name = WEEKDAY_NAMES[d.weekday()]
    except (ValueError, TypeError):
        return RouteResult(
            outcome="OK",
            route_id=route_id,
            delivery_date=delivery_date,
            allowed_days=allowed_days,
            explanation=f"Cannot parse delivery_date '{delivery_date}'; no restriction applied.",
        )

    if day_name not in allowed_days:
        return RouteResult(
            outcome="REJECTED",
            route_id=route_id,
            delivery_date=delivery_date,
            allowed_days=allowed_days,
            explanation=(
                f"Delivery on {day_name} is not available for route '{route_id}'. "
                f"Allowed days: {', '.join(allowed_days)}."
            ),
        )

    return RouteResult(
        outcome="OK",
        route_id=route_id,
        delivery_date=delivery_date,
        allowed_days=allowed_days,
        explanation=f"Delivery on {day_name} is allowed for route '{route_id}'.",
    )
