"""
Task 4.3 / 5.4 / 6.8 -- Agent pipeline entry point.

run(payload, conn) orchestrates:
  1. get_or_create conversation
  2. save inbound message (idempotent)
  3. perceive
  4. extract (intent + language + order data)
  5. For order intents: SKU matching
  6. Rules engine: stock -> scheme -> credit -> mov -> route -> threshold -> escalation
  7. Persist order status, approvals row (if escalated), update order_items qty
  8. Save agent_trace
  9. Return PipelineResult
"""

from __future__ import annotations

import json
import sqlite3
import uuid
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
    conn.row_factory = sqlite3.Row
    existing = conn.execute(
        "SELECT * FROM messages WHERE message_id = ?", (payload.message_id,)
    ).fetchone()
    if existing is not None:
        return dict(existing)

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
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM messages WHERE message_id = ?", (payload.message_id,)
        ).fetchone()
        if row is None:
            raise
        return dict(row)


def _update_conversation_for_order(
    conn: sqlite3.Connection,
    conversation_id: str,
    order_id: str,
    state: str,
    context: dict[str, Any] | None = None,
) -> None:
    context_json = json.dumps(context) if context is not None else None
    conn.execute(
        """
        UPDATE conversations
        SET current_order_id = ?, state = ?, context_json = ?, updated_at = datetime('now')
        WHERE id = ?
        """,
        (order_id, state, context_json, conversation_id),
    )
    conn.commit()


def _run_rules(
    order_id: str,
    buyer: dict[str, Any],
    order_items_payload: list[dict[str, Any]],
    matched_items_db: list[dict[str, Any]],
    delivery_date: str | None,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    """
    Run the full rules chain and return a dict of results for tracing.
    Updates order_items qty_confirmed in DB.
    Returns {"stock", "scheme", "credit", "mov", "route", "threshold",
             "escalation", "final_status", "net_total", "gross_total",
             "discount_amount", "scheme_name"}.
    """
    from app.rules.stock import check_stock
    from app.rules.scheme import apply_scheme
    from app.rules.credit import check_credit
    from app.rules.mov import check_mov
    from app.rules.route import check_route
    from app.rules.threshold import check_threshold
    from app.rules.escalation import should_escalate

    route_id = buyer.get("route_id", "unknown")
    buyer_id = buyer["id"]

    # --- Stock ---
    stock_result = check_stock(order_items_payload, conn)

    # Update order_items with confirmed quantities from stock check
    for db_item, stock_line in zip(matched_items_db, stock_result.items):
        new_status = stock_line.status  # "OK" | "PARTIAL_FILL" | "OUT_OF_STOCK"
        repo.update_order_item_qty(conn, db_item["id"], stock_line.qty_confirmed, new_status)
        # Reflect confirmed qty back into the payload list for scheme calc
        db_item["qty_confirmed"] = stock_line.qty_confirmed

    # Rebuild items with confirmed quantities for downstream rules
    confirmed_items = [
        {**item, "qty_confirmed": sl.qty_confirmed}
        for item, sl in zip(order_items_payload, stock_result.items)
    ]

    # --- Scheme ---
    scheme_result = apply_scheme(confirmed_items, conn, route_id=route_id)

    gross_total = scheme_result.gross_total
    discount_amount = scheme_result.discount_amount
    net_total = scheme_result.net_total
    scheme_name = scheme_result.scheme_name

    # --- Credit ---
    credit_result = check_credit(buyer_id, net_total, conn)

    # --- MOV ---
    mov_result = check_mov(route_id, net_total, conn)

    # --- Route ---
    route_result = check_route(route_id, delivery_date, conn)

    # --- Threshold ---
    threshold_result = check_threshold(route_id, net_total, conn)

    # --- Escalation ---
    escalation = should_escalate([
        credit_result, mov_result, route_result, threshold_result
    ])

    # Determine final order status
    if mov_result.outcome == "REJECTED":
        final_status = "REJECTED"
    elif escalation.escalate:
        final_status = "PENDING_APPROVAL"
    else:
        final_status = "DRAFT"

    return {
        "stock": stock_result,
        "scheme": scheme_result,
        "credit": credit_result,
        "mov": mov_result,
        "route": route_result,
        "threshold": threshold_result,
        "escalation": escalation,
        "final_status": final_status,
        "gross_total": gross_total,
        "discount_amount": discount_amount,
        "net_total": net_total,
        "scheme_name": scheme_name,
    }


def run(
    payload: Any,
    conn: sqlite3.Connection,
    index: CatalogIndex | None = None,
) -> PipelineResult:
    sie = SIEClient()
    catalog: CatalogIndex = index if index is not None else _global_catalog_index

    # 1. Conversation
    conversation = repo.get_or_create_conversation(conn, payload.from_)

    # 2. Message (idempotent)
    msg = _get_or_save_message(conn, conversation["id"], payload)

    # 3. Perceive
    perception = perceive(
        message_type=payload.type,
        body=payload.body,
        media_ref=payload.media_ref,
        sie=sie,
    )
    if perception.text and perception.text != payload.body:
        conn.execute("UPDATE messages SET body = ? WHERE id = ?", (perception.text, msg["id"]))
        conn.commit()

    # 4. Extract
    extraction = extract(
        text=perception.text or "",
        conversation_id=conversation["id"],
        conn=conn,
        sie=sie,
    )

    matches: list[MatchResult] = []
    order_id: str | None = None
    pipeline_status = "received"
    rules_trace: dict[str, Any] = {}

    if extraction.intent in ORDER_INTENTS and extraction.order_data is not None:
        items = extraction.order_data.get("items", [])
        buyer = repo.get_or_create_buyer_stub(conn, payload.from_)
        buyer_id = buyer["id"]

        if items:
            if not catalog.is_built:
                catalog.build(conn, sie)

            # 5. Match
            matches = [match_item(item.get("raw_name", ""), catalog, sie) for item in items]

            any_ambiguous = any(m.decision == "ambiguous" for m in matches)
            any_matched = any(m.decision == "matched" for m in matches)

            if any_ambiguous:
                pre_status = "CLARIFYING"
            else:
                pre_status = "DRAFT"

            # Save order (pre-rules status)
            order_row = repo.save_order(
                conn, buyer_id=buyer_id, conversation_id=conversation["id"], status=pre_status
            )
            order_id = order_row["id"]

            # Save order_items
            order_items_payload: list[dict[str, Any]] = [
                {
                    "raw_name": it.get("raw_name", ""),
                    "sku_id": mr.sku_id,
                    "qty_requested": float(it.get("qty", 0)),
                    "qty_confirmed": float(it.get("qty", 0)),
                    "unit": it.get("unit"),
                    "pack_size": it.get("pack_size"),
                    "confidence": mr.confidence,
                    "match_decision": mr.decision,
                    "status": "PENDING",
                }
                for it, mr in zip(items, matches)
            ]
            matched_items_db = repo.save_order_items(conn, order_id, order_items_payload)

            if any_ambiguous:
                # Clarification needed — skip rules, set CLARIFYING state
                clarify_items = [
                    {"raw_name": it.get("raw_name", ""), "options": mr.candidates_with_scores[:5]}
                    for it, mr in zip(items, matches)
                    if mr.decision == "ambiguous"
                ]
                _update_conversation_for_order(
                    conn, conversation["id"], order_id, "CLARIFYING",
                    {"clarify_items": clarify_items}
                )
                pipeline_status = "clarifying"
            else:
                # 6. Rules engine
                delivery_date = extraction.order_data.get("delivery_date")
                rules = _run_rules(
                    order_id, buyer, order_items_payload, matched_items_db,
                    delivery_date, conn
                )
                rules_trace = {
                    "stock": rules["stock"].explanation,
                    "scheme": rules["scheme"].explanation,
                    "credit": rules["credit"].explanation,
                    "mov": rules["mov"].explanation,
                    "route": rules["route"].explanation,
                    "threshold": rules["threshold"].explanation,
                    "escalation": rules["escalation"].explanation,
                }

                # Update order with totals and final status
                repo.update_order(
                    conn, order_id,
                    status=rules["final_status"],
                    gross_total=rules["gross_total"],
                    discount_amount=rules["discount_amount"],
                    net_total=rules["net_total"],
                    scheme_name=rules["scheme_name"],
                )

                # Create approvals row if needed
                if rules["final_status"] == "PENDING_APPROVAL":
                    escalation_reasons = ", ".join(rules["escalation"].reasons)
                    repo.save_approval(
                        conn,
                        order_id=order_id,
                        token=str(uuid.uuid4()),
                        reason=escalation_reasons,
                        snapshot_json=json.dumps({
                            "gross_total": rules["gross_total"],
                            "net_total": rules["net_total"],
                            "scheme_name": rules["scheme_name"],
                        }),
                    )

                _update_conversation_for_order(
                    conn, conversation["id"], order_id, rules["final_status"]
                )
                pipeline_status = rules["final_status"].lower()
        else:
            pipeline_status = "received"

    # 7. Trace
    _trace_items = extraction.order_data.get("items", []) if extraction.order_data else []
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
        "matches": [
            {
                "raw_name": _trace_items[i].get("raw_name", "") if i < len(_trace_items) else "",
                "decision": m.decision,
                "sku_id": m.sku_id,
                "confidence": m.confidence,
                "top_candidates": m.candidates_with_scores[:3],
            }
            for i, m in enumerate(matches)
        ],
        "rules": rules_trace,
    })

    trace = repo.save_trace(conn, message_id=msg["id"], order_id=order_id, trace_json=trace_data)

    return PipelineResult(
        trace_id=trace["id"],
        conversation_id=conversation["id"],
        message_db_id=msg["id"],
        order_id=order_id,
        status=pipeline_status,
        reply_text="",
        perception=perception,
        extraction=extraction,
        matches=matches,
    )
