"""
Task 4.3 / 5.4 -- Agent pipeline entry point.

run(payload, conn) orchestrates:
  1. get_or_create conversation
  2. save inbound message (idempotent: reuses existing row on duplicate message_id)
  3. perceive (transcribe / OCR / doc-parse / pass-through)
  4. extract (intent + language + order data)
  5. For new_order / reorder intents: SKU matching → save order + items → update conversation state
  6. save agent_trace
  7. return PipelineResult

Matching, rules, reply generation, and guard are added in Tasks 5-7.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.agent.extract import ExtractionResult, extract
from app.agent.indexer import CatalogIndex, catalog_index as _global_catalog_index
from app.agent.match import MatchResult, match_item
from app.agent.perceive import PerceptionResult, perceive
from app.db import repositories as repo
from app.services.sie_client import SIEClient

ORDER_INTENTS = frozenset({"new_order", "reorder"})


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
    matches: list[MatchResult] = field(default_factory=list)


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


def _run_matching(
    items: list[dict[str, Any]],
    index: CatalogIndex,
    sie: SIEClient,
) -> list[MatchResult]:
    """Run match_item for each extracted item."""
    results: list[MatchResult] = []
    for item in items:
        raw_name = item.get("raw_name", "")
        mr = match_item(raw_name, index, sie)
        results.append(mr)
    return results


def _update_conversation_for_order(
    conn: sqlite3.Connection,
    conversation_id: str,
    order_id: str,
    state: str,
    context: dict[str, Any] | None = None,
) -> None:
    """Update conversations.current_order_id, .state, and .context_json."""
    context_json = json.dumps(context) if context is not None else None
    conn.execute(
        """
        UPDATE conversations
        SET current_order_id = ?,
            state = ?,
            context_json = ?,
            updated_at = datetime('now')
        WHERE id = ?
        """,
        (order_id, state, context_json, conversation_id),
    )
    conn.commit()


def run(
    payload: Any,
    conn: sqlite3.Connection,
    index: CatalogIndex | None = None,
) -> PipelineResult:
    """
    Execute the full pipeline for one inbound message.

    Parameters
    ----------
    payload : WhatsAppPayload (from app.api.webhook)
    conn    : active SQLite connection
    index   : CatalogIndex to use; falls back to module-level singleton.
              Pass an explicit index in tests to avoid rebuilding each call.
    """
    sie = SIEClient()

    # Use provided index or fall back to global singleton
    catalog: CatalogIndex = index if index is not None else _global_catalog_index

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

    # 5. Order processing for order intents
    matches: list[MatchResult] = []
    order_id: str | None = None
    pipeline_status = "received"

    if extraction.intent in ORDER_INTENTS and extraction.order_data is not None:
        items = extraction.order_data.get("items", [])

        # Resolve buyer (get existing or create stub)
        buyer = repo.get_or_create_buyer_stub(conn, payload.from_)
        buyer_id = buyer["id"]

        if items:
            # 5a. Build / rebuild catalog index if empty
            if not catalog.is_built:
                catalog.build(conn, sie)

            # 5b. Run SKU matching on each item
            matches = _run_matching(items, catalog, sie)

            # 5c. Determine overall order state
            any_ambiguous = any(m.decision == "ambiguous" for m in matches)
            any_matched = any(m.decision == "matched" for m in matches)

            if any_ambiguous:
                order_status = "CLARIFYING"
                conv_state = "CLARIFYING"
            elif any_matched:
                order_status = "DRAFT"
                conv_state = "DRAFT"
            else:
                order_status = "DRAFT"
                conv_state = "DRAFT"

            # 5d. Create orders row
            order_row = repo.save_order(
                conn,
                buyer_id=buyer_id,
                conversation_id=conversation["id"],
                status=order_status,
            )
            order_id = order_row["id"]

            # 5e. Create order_items rows
            order_items_payload: list[dict[str, Any]] = []
            for extracted_item, match_result in zip(items, matches):
                order_items_payload.append({
                    "raw_name": extracted_item.get("raw_name", ""),
                    "sku_id": match_result.sku_id,
                    "qty_requested": float(extracted_item.get("qty", 0)),
                    "qty_confirmed": float(extracted_item.get("qty", 0)),
                    "unit": extracted_item.get("unit"),
                    "pack_size": extracted_item.get("pack_size"),
                    "confidence": match_result.confidence,
                    "match_decision": match_result.decision,
                    "status": "PENDING",
                })
            repo.save_order_items(conn, order_id, order_items_payload)

            # 5f. Build clarification context if needed
            context: dict[str, Any] | None = None
            if any_ambiguous:
                clarify_items = []
                for extracted_item, match_result in zip(items, matches):
                    if match_result.decision == "ambiguous":
                        clarify_items.append({
                            "raw_name": extracted_item.get("raw_name", ""),
                            "options": match_result.candidates_with_scores[:5],
                        })
                context = {"clarify_items": clarify_items}

            # 5g. Update conversation
            _update_conversation_for_order(
                conn,
                conversation["id"],
                order_id,
                conv_state,
                context,
            )
            pipeline_status = order_status.lower()
        else:
            # No items extracted — still create a stub buyer but no order
            pipeline_status = "received"

    # 6. Build trace JSON (includes match data)
    _trace_items = extraction.order_data.get("items", []) if extraction.order_data else []
    match_trace = [
        {
            "raw_name": _trace_items[i].get("raw_name", "") if i < len(_trace_items) else "",
            "decision": m.decision,
            "sku_id": m.sku_id,
            "confidence": m.confidence,
            "top_candidates": m.candidates_with_scores[:3],
        }
        for i, m in enumerate(matches)
    ]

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
        "matches": match_trace,
    })

    trace = repo.save_trace(
        conn,
        message_id=msg["id"],
        order_id=order_id,
        trace_json=trace_data,
    )

    return PipelineResult(
        trace_id=trace["id"],
        conversation_id=conversation["id"],
        message_db_id=msg["id"],
        order_id=order_id,
        status=pipeline_status,
        reply_text="",          # reply generation added in Task 7
        perception=perception,
        extraction=extraction,
        matches=matches,
    )
