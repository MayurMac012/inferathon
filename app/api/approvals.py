"""
Task 3.5 -- Owner approval workflow API.

GET  /approvals                      -- list all pending approvals
POST /approvals/{approval_id}/approve
POST /approvals/{approval_id}/reject
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------

class ApprovalRecord(BaseModel):
    id: str
    order_id: str
    token: str
    reason: str
    snapshot_json: Any
    decided_by: str | None
    decided_at: str | None
    created_at: str


class ApprovalResult(BaseModel):
    approval_id: str
    order_id: str
    decision: str   # "approved" | "rejected"
    decided_by: str
    decided_at: str


class ApprovalAction(BaseModel):
    decided_by: str = "owner"


# ---------------------------------------------------------------------------
# Dependency: DB connection
# ---------------------------------------------------------------------------

def _get_conn():  # type: ignore[return]
    from app.main import get_db
    return get_db()


def _row_to_approval(row: Any) -> ApprovalRecord:
    d = dict(row)
    return ApprovalRecord(
        id=d["id"],
        order_id=d["order_id"],
        token=d["token"],
        reason=d["reason"],
        snapshot_json=json.loads(d["snapshot_json"]) if d.get("snapshot_json") else None,
        decided_by=d.get("decided_by"),
        decided_at=d.get("decided_at"),
        created_at=d["created_at"],
    )


# ---------------------------------------------------------------------------
# GET /approvals
# ---------------------------------------------------------------------------

@router.get("/approvals", response_model=list[ApprovalRecord])
async def list_approvals() -> list[ApprovalRecord]:
    conn = _get_conn()
    conn.row_factory = __import__("sqlite3").Row
    rows = conn.execute(
        "SELECT * FROM approvals WHERE decided_at IS NULL ORDER BY created_at DESC"
    ).fetchall()
    return [_row_to_approval(r) for r in rows]


# ---------------------------------------------------------------------------
# POST /approvals/{approval_id}/approve
# ---------------------------------------------------------------------------

@router.post("/approvals/{approval_id}/approve", response_model=ApprovalResult)
async def approve_order(approval_id: str, body: ApprovalAction = ApprovalAction()) -> ApprovalResult:
    from app.db import repositories as repo
    conn = _get_conn()

    appr = repo.get_approval(conn, approval_id)
    if appr is None:
        raise HTTPException(status_code=404, detail=f"Approval {approval_id!r} not found")

    updated = repo.update_approval(conn, approval_id, decided_by=body.decided_by)
    if updated is None:
        raise HTTPException(status_code=500, detail="Failed to update approval")

    # Transition order status to CONFIRMED
    conn.execute(
        "UPDATE orders SET status = 'CONFIRMED', updated_at = ? WHERE id = ?",
        (updated["decided_at"], appr["order_id"]),
    )
    conn.commit()

    return ApprovalResult(
        approval_id=approval_id,
        order_id=appr["order_id"],
        decision="approved",
        decided_by=updated["decided_by"],
        decided_at=updated["decided_at"],
    )


# ---------------------------------------------------------------------------
# POST /approvals/{approval_id}/reject
# ---------------------------------------------------------------------------

@router.post("/approvals/{approval_id}/reject", response_model=ApprovalResult)
async def reject_order(approval_id: str, body: ApprovalAction = ApprovalAction()) -> ApprovalResult:
    from app.db import repositories as repo
    conn = _get_conn()

    appr = repo.get_approval(conn, approval_id)
    if appr is None:
        raise HTTPException(status_code=404, detail=f"Approval {approval_id!r} not found")

    updated = repo.update_approval(
        conn, approval_id, decided_by=body.decided_by
    )
    if updated is None:
        raise HTTPException(status_code=500, detail="Failed to update approval")

    # Transition order status to REJECTED
    conn.execute(
        "UPDATE orders SET status = 'REJECTED', updated_at = ? WHERE id = ?",
        (updated["decided_at"], appr["order_id"]),
    )
    conn.commit()

    return ApprovalResult(
        approval_id=approval_id,
        order_id=appr["order_id"],
        decision="rejected",
        decided_by=updated["decided_by"],
        decided_at=updated["decided_at"],
    )
