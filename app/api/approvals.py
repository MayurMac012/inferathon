"""
Tasks 3.5 + 7.3 -- Owner approval workflow API.

GET  /approvals                      -- list all pending approvals
POST /approvals/{approval_id}/approve  -- CONFIRMED + guard-checked buyer reply
POST /approvals/{approval_id}/reject   -- REJECTED  + guard-checked buyer reply
"""

from __future__ import annotations

import json
import sqlite3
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
    decision: str
    decided_by: str
    decided_at: str
    reply_sent: bool = False


class ApprovalAction(BaseModel):
    decided_by: str = "owner"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_conn() -> sqlite3.Connection:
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


def _send_buyer_reply(
    conn: sqlite3.Connection,
    order_id: str,
    draft_text: str,
) -> bool:
    """
    Compose a guard-checked reply and send via WhatsApp adapter.
    Returns True if the guard passed.
    """
    import os
    from app.services.sie_client import SIEClient
    from app.services.whatsapp import get_whatsapp_adapter

    try:
        # Look up buyer phone via orders -> buyers
        conn.row_factory = sqlite3.Row
        order_row = conn.execute("SELECT buyer_id FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order_row is None:
            return False

        buyer_row = conn.execute(
            "SELECT phone FROM buyers WHERE id = ?", (order_row["buyer_id"],)
        ).fetchone()
        if buyer_row is None:
            return False

        buyer_phone = buyer_row["phone"]

        # Get language from conversations
        conv_row = conn.execute(
            "SELECT language FROM conversations WHERE buyer_phone = ?", (buyer_phone,)
        ).fetchone()
        language = conv_row["language"] if conv_row else "hinglish"

        sie = SIEClient()

        # Adapt for language
        if language in ("hinglish", "marathi"):
            gen = sie.generate_reply(draft_text, language)
            final_text = gen.get("text", draft_text)
        else:
            final_text = draft_text

        # Guard check
        guard = sie.guard(final_text)
        if guard.get("verdict", "SAFE") == "UNSAFE":
            final_text = "Aapka order update hua hai. Kripaya dobara contact karein."

        adapter = get_whatsapp_adapter()
        adapter.send(buyer_phone, final_text, conn)
        return True

    except Exception:
        return False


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
async def approve_order(
    approval_id: str,
    body: ApprovalAction = ApprovalAction(),
) -> ApprovalResult:
    from app.db import repositories as repo
    conn = _get_conn()

    appr = repo.get_approval(conn, approval_id)
    if appr is None:
        raise HTTPException(status_code=404, detail=f"Approval {approval_id!r} not found")

    updated = repo.update_approval(conn, approval_id, decided_by=body.decided_by)
    if updated is None:
        raise HTTPException(status_code=500, detail="Failed to update approval")

    # Transition order to CONFIRMED
    conn.execute(
        "UPDATE orders SET status = 'CONFIRMED', updated_at = ? WHERE id = ?",
        (updated["decided_at"], appr["order_id"]),
    )
    conn.commit()

    # Send guard-checked buyer notification
    reply_sent = _send_buyer_reply(
        conn, appr["order_id"],
        "Aapka order confirm ho gaya hai! Delivery schedule mein add kar diya gaya hai.",
    )

    return ApprovalResult(
        approval_id=approval_id,
        order_id=appr["order_id"],
        decision="approved",
        decided_by=updated["decided_by"],
        decided_at=updated["decided_at"],
        reply_sent=reply_sent,
    )


# ---------------------------------------------------------------------------
# POST /approvals/{approval_id}/reject
# ---------------------------------------------------------------------------

@router.post("/approvals/{approval_id}/reject", response_model=ApprovalResult)
async def reject_order(
    approval_id: str,
    body: ApprovalAction = ApprovalAction(),
) -> ApprovalResult:
    from app.db import repositories as repo
    conn = _get_conn()

    appr = repo.get_approval(conn, approval_id)
    if appr is None:
        raise HTTPException(status_code=404, detail=f"Approval {approval_id!r} not found")

    updated = repo.update_approval(conn, approval_id, decided_by=body.decided_by)
    if updated is None:
        raise HTTPException(status_code=500, detail="Failed to update approval")

    # Transition order to REJECTED
    conn.execute(
        "UPDATE orders SET status = 'REJECTED', updated_at = ? WHERE id = ?",
        (updated["decided_at"], appr["order_id"]),
    )
    conn.commit()

    # Send guard-checked buyer notification
    reply_sent = _send_buyer_reply(
        conn, appr["order_id"],
        "Hum aapka order is waqt process nahi kar sake. Kripaya dobara try karein.",
    )

    return ApprovalResult(
        approval_id=approval_id,
        order_id=appr["order_id"],
        decision="rejected",
        decided_by=updated["decided_by"],
        decided_at=updated["decided_at"],
        reply_sent=reply_sent,
    )
