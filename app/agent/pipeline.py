"""
Task 4.3 -- Agent pipeline entry point.

run(payload, conn) orchestrates:
  1. get_or_create conversation
  2. save inbound message (idempotent: reuses existing row on duplicate message_id)
  3. perceive (transcribe / OCR / doc-parse / pass-through)
  4. extract (intent + language + order data)
  5. save agent_trace
  6. return PipelineResult

Matching, rules, reply generation, and guard are added in Tasks 5-7.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.agent.extract import ExtractionResult, extract
from app.agent.perceive import PerceptionResult, perceive
from app.db import repositories as repo
from app.services.sie_client import SIEClient


@dataclass
class PipelineResult:
    trace_id: str
    conversation_id: str
    message_db_id: str
    order_id: str | None
    status: str
    reply_text: str
    perception: PerceptionResult | None = None
    extraction: ExtractionResult | None = None


def _get_or_save_message(
    conn: sqlite3.Connection,
    conversation_id: str,
    payload: Any,
) -> dict[str, Any]:
    """
    Insert the inbound message row, or return the existing row if the
    message_id was already seen (WhatsApp can redeliver identical webhooks).
    """
    conn.row_factory = sqlite3.Row
    existing = conn.execute(
        "SELECT * FROM messages WHERE message_id = ?",
        (payload.message_id,),
    ).fetchone()
    if existing is not None:
        return dict(existing)

    # Only serialise media_ref when it is not None; pass None otherwise.
    media_ref_json: str | None = None
    if payload.media_ref is not None:
        media_ref_json = json.dumps(
            {"data": payload.media_ref.data, "format": payload.media_ref.format}
        )

    try:
        return repo.save_message(
            conn,
            conversation_id=conversation_id,
            message_id=payload.message_id,
            direction="inbound",
            type_=payload.type,
            body=payload.body,
            media_ref=media_ref_json,
            raw_payload=payload.model_dump_json(by_alias=True),
        )
    except sqlite3.IntegrityError:
        # Race condition: another request inserted the same message_id between
        # our SELECT and INSERT.  Fetch and return the existing row.
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM messages WHERE message_id = ?",
            (payload.message_id,),
        ).fetchone()
        if row is None:
            raise  # genuinely unexpected — re-raise
        return dict(row)


def run(payload: Any, conn: sqlite3.Connection) -> PipelineResult:
    """
    Execute the perception + extraction pipeline for one inbound message.

    Parameters
    ----------
    payload : WhatsAppPayload (from app.api.webhook)
    conn    : active SQLite connection
    """
    sie = SIEClient()

    # 1. Conversation
    conversation = repo.get_or_create_conversation(conn, payload.from_)

    # 2. Persist inbound message (idempotent)
    msg = _get_or_save_message(conn, conversation["id"], payload)

    # 3. Perceive
    perception = perceive(
        message_type=payload.type,
        body=payload.body,
        media_ref=payload.media_ref,
        sie=sie,
    )

    # Update messages.body with perceived text if it changed
    if perception.text and perception.text != payload.body:
        conn.execute(
            "UPDATE messages SET body = ? WHERE id = ?",
            (perception.text, msg["id"]),
        )
        conn.commit()

    # 4. Extract
    extraction = extract(
        text=perception.text or "",
        conversation_id=conversation["id"],
        conn=conn,
        sie=sie,
    )

    # 5. Build trace JSON
    trace_data = json.dumps({
        "perception": {
            "text": perception.text,
            "model_used": perception.model_used,
            "message_type": perception.message_type,
            "raw_output": perception.raw_output,
        },
        "intent": extraction.intent,
        "confidence": extraction.confidence,
        "language": extraction.language,
        "order_data": extraction.order_data,
    })

    trace = repo.save_trace(
        conn,
        message_id=msg["id"],
        trace_json=trace_data,
    )

    return PipelineResult(
        trace_id=trace["id"],
        conversation_id=conversation["id"],
        message_db_id=msg["id"],
        order_id=None,          # SKU matching / order persistence added in Task 5
        status="received",
        reply_text="",          # reply generation added in Task 7
        perception=perception,
        extraction=extraction,
    )
