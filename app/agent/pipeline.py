"""
Task 4.3 / 5.4 / 6.8 / 7.2 -- Agent pipeline entry point.

run(payload, conn, index) orchestrates:
  1. get_or_create conversation
  2. Multi-turn routing: if conversation.state == CLARIFYING, handle selection
  3. save inbound message (idempotent)
  4. perceive
  5. extract (intent + language + order data)
  6. For new_order/reorder: SKU matching
  7. Rules engine: stock -> scheme -> credit -> mov -> route -> threshold -> escalation
  8. Persist order status, approvals row (if escalated), update order_items qty
  9. Compose reply via reply.compose_reply() -> guard check
  10. Persist outbound message, save agent_trace
  11. Return PipelineResult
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
from app.agent.reply import ReplyResult, compose_reply
from app.db import repositories as repo
from app.services.sie_client import SIEClient
from app.services.whatsapp import get_whatsapp_adapter

ORDER_INTENTS = frozenset({"new_order", "reorder"})

CONFIRMATION_TOKENS = frozenset({
    "yes", "haan", "han", "ho", "confirm", "ok", "okay",
    "ha", "haa", "done", "sure", "theek", "thik",
})


@dataclass
class PipelineResult:
    trace_id: str
    conversation_id: str
    message_db_id: str
    order_id: str | None
    status: str
    reply_text: str
    guard_verdict: str = "SAFE"
    perception: PerceptionResult | None = None
    extraction: ExtractionResult | None = None
    matches: list[MatchResult] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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


def _update_conversation(
    conn: sqlite3.Connection,
    conversation_id: str,
    state: str,
    order_id: str | None = None,
    context: dict[str, Any] | None = None,
) -> None:
    context_json = json.dumps(context) if context is not None else None
    conn.execute(
        """UPDATE conversations
           SET state = ?, current_order_id = COALESCE(?, current_order_id),
               context_json = ?, updated_at = datetime('now')
           WHERE id = ?""",
        (state, order_id, context_json, conversation_id),
    )
    conn.commit()


def _persist_outbound(
    conn: sqlite3.Connection,
    conversation_id: str,
    reply_text: str,
    buyer_phone: str,
) -> None:
    """Save outbound message to DB and dispatch via WhatsApp adapter."""
    try:
        repo.save_message(
            conn,
            conversation_id=conversation_id,
            message_id=f"out_{uuid.uuid4().hex[:12]}",
            direction="outbound",
            type_="text",
            body=reply_text,
        )
    except Exception:
        pass  # never crash on outbound persistence failure

    try:
        adapter = get_whatsapp_adapter()
        adapter.send(buyer_phone, reply_text, conn)
    except Exception:
        pass  # WhatsApp send failures must not block the pipeline response


# ---------------------------------------------------------------------------
# Multi-turn: clarification resolution
# ---------------------------------------------------------------------------

def _resolve_clarification(
    text: str,
    conversation: dict[str, Any],
    conn: sqlite3.Connection,
    sie: SIEClient,
    catalog: CatalogIndex,
) -> tuple[bool, str | None]:
    """
    Try to resolve a pending clarification from context_json.

    Returns (resolved: bool, order_id: str | None).
    """
    ctx_raw = conversation.get("context_json") or "{}"
    try:
        ctx = json.loads(ctx_raw)
    except (json.JSONDecodeError, TypeError):
        ctx = {}

    clarify_items = ctx.get("clarify_items", [])
    if not clarify_items:
        return False, conversation.get("current_order_id")

    order_id = conversation.get("current_order_id")
    if not order_id:
        return False, None

    # Parse buyer's selection: "1", "2", "3" or a name fragment
    text_stripped = text.strip()
    selection_index: int | None = None
    if text_stripped.isdigit():
        selection_index = int(text_stripped) - 1  # 0-based

    conn.row_factory = sqlite3.Row

    resolved_any = False
    for clarify_item in clarify_items:
        raw_name = clarify_item.get("raw_name", "")
        options = clarify_item.get("options", [])
        if not options:
            continue

        chosen_sku: str | None = None
        if selection_index is not None and 0 <= selection_index < len(options):
            chosen_sku = options[selection_index].get("sku_id")
        else:
            # Name-fragment match
            low = text_stripped.lower()
            for opt in options:
                opt_name = opt.get("name", "").lower()
                if low in opt_name or opt_name.startswith(low):
                    chosen_sku = opt.get("sku_id")
                    break
            if chosen_sku is None and options:
                # Fallback: first option
                chosen_sku = options[0].get("sku_id")

        if chosen_sku:
            # Update the order_items row for this raw_name
            conn.execute(
                """UPDATE order_items SET sku_id = ?, match_decision = 'matched', status = 'PENDING'
                   WHERE order_id = ? AND raw_name = ?""",
                (chosen_sku, order_id, raw_name),
            )
            resolved_any = True

    if resolved_any:
        conn.commit()

    return resolved_any, order_id


# ---------------------------------------------------------------------------
# Rules runner (extracted for reuse)
# ---------------------------------------------------------------------------

def _run_rules(
    order_id: str,
    buyer: dict[str, Any],
    order_items_payload: list[dict[str, Any]],
    matched_items_db: list[dict[str, Any]],
    delivery_date: str | None,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    from app.rules.stock import check_stock
    from app.rules.scheme import apply_scheme
    from app.rules.credit import check_credit
    from app.rules.mov import check_mov
    from app.rules.route import check_route
    from app.rules.threshold import check_threshold
    from app.rules.escalation import should_escalate

    route_id = buyer.get("route_id", "unknown")
    buyer_id = buyer["id"]

    stock_result = check_stock(order_items_payload, conn)

    for db_item, stock_line in zip(matched_items_db, stock_result.items):
        repo.update_order_item_qty(conn, db_item["id"], stock_line.qty_confirmed, stock_line.status)
        db_item["qty_confirmed"] = stock_line.qty_confirmed

    confirmed_items = [
        {**item, "qty_confirmed": sl.qty_confirmed}
        for item, sl in zip(order_items_payload, stock_result.items)
    ]

    scheme_result = apply_scheme(confirmed_items, conn, route_id=route_id)
    gross_total = scheme_result.gross_total
    discount_amount = scheme_result.discount_amount
    net_total = scheme_result.net_total
    scheme_name = scheme_result.scheme_name

    credit_result = check_credit(buyer_id, net_total, conn)
    mov_result = check_mov(route_id, net_total, conn)
    route_result = check_route(route_id, delivery_date, conn)
    threshold_result = check_threshold(route_id, net_total, conn)

    escalation = should_escalate([credit_result, mov_result, route_result, threshold_result])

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


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run(
    payload: Any,
    conn: sqlite3.Connection,
    index: CatalogIndex | None = None,
) -> PipelineResult:
    sie = SIEClient()
    catalog: CatalogIndex = index if index is not None else _global_catalog_index

    # 1. Conversation
    conversation = repo.get_or_create_conversation(conn, payload.from_)
    language = conversation.get("language", "hinglish")

    # --- Multi-turn routing ---
    conv_state = conversation.get("state", "IDLE")

    # Confirmation token: DRAFT -> PENDING_APPROVAL
    if conv_state == "DRAFT":
        body_lower = (payload.body or "").strip().lower()
        if body_lower in CONFIRMATION_TOKENS:
            order_id = conversation.get("current_order_id")
            if order_id:
                repo.update_order(conn, order_id, status="PENDING_APPROVAL")
                _update_conversation(conn, conversation["id"], "PENDING_APPROVAL", order_id)
                # Save inbound confirmation message
                msg = _get_or_save_message(conn, conversation["id"], payload)
                trace = repo.save_trace(
                    conn, message_id=msg["id"], order_id=order_id,
                    trace_json=json.dumps({"event": "buyer_confirmed", "token": body_lower}),
                )
                # Create approvals row if none exists
                existing_appr = conn.execute(
                    "SELECT id FROM approvals WHERE order_id = ? AND decided_at IS NULL",
                    (order_id,),
                ).fetchone()
                if existing_appr is None:
                    repo.save_approval(
                        conn, order_id=order_id,
                        token=str(uuid.uuid4()),
                        reason="BUYER_CONFIRMED",
                    )
                # Reply
                reply = compose_reply(
                    type("R", (), {"status": "pending_approval", "matches": [], "extraction": None})(),
                    language, sie, conn, msg["id"],
                )
                _persist_outbound(conn, conversation["id"], reply.text, payload.from_)
                return PipelineResult(
                    trace_id=trace["id"],
                    conversation_id=conversation["id"],
                    message_db_id=msg["id"],
                    order_id=order_id,
                    status="pending_approval",
                    reply_text=reply.text,
                    guard_verdict=reply.guard_verdict,
                )

    # Clarification resolution: CLARIFYING -> continue rules
    if conv_state == "CLARIFYING":
        resolved, order_id = _resolve_clarification(
            payload.body or "", conversation, conn, sie, catalog
        )
        if resolved and order_id:
            msg = _get_or_save_message(conn, conversation["id"], payload)

            # Reload order_items after resolution
            conn.row_factory = sqlite3.Row
            matched_items_db = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM order_items WHERE order_id = ?", (order_id,)
                ).fetchall()
            ]
            buyer = repo.get_or_create_buyer_stub(conn, payload.from_)
            order_items_payload = [
                {
                    "raw_name": it["raw_name"],
                    "sku_id": it["sku_id"],
                    "qty_requested": it["qty_requested"],
                    "qty_confirmed": it["qty_confirmed"],
                    "unit": it["unit"],
                    "pack_size": it["pack_size"],
                    "confidence": it["confidence"],
                    "match_decision": it["match_decision"],
                    "status": it["status"],
                }
                for it in matched_items_db
            ]

            rules = _run_rules(order_id, buyer, order_items_payload, matched_items_db, None, conn)
            repo.update_order(
                conn, order_id,
                status=rules["final_status"],
                gross_total=rules["gross_total"],
                discount_amount=rules["discount_amount"],
                net_total=rules["net_total"],
                scheme_name=rules["scheme_name"],
            )

            if rules["final_status"] == "PENDING_APPROVAL":
                repo.save_approval(
                    conn, order_id=order_id,
                    token=str(uuid.uuid4()),
                    reason=", ".join(rules["escalation"].reasons),
                )

            _update_conversation(conn, conversation["id"], rules["final_status"], order_id)

            # Build a minimal result for reply composition
            class _MiniResult:
                status = rules["final_status"].lower()
                matches: list = []
                extraction = None

            reply = compose_reply(_MiniResult(), language, sie, conn, msg["id"])
            _persist_outbound(conn, conversation["id"], reply.text, payload.from_)

            trace = repo.save_trace(
                conn, message_id=msg["id"], order_id=order_id,
                trace_json=json.dumps({
                    "event": "clarification_resolved",
                    "rules": {
                        "stock": rules["stock"].explanation,
                        "final_status": rules["final_status"],
                    },
                }),
            )
            return PipelineResult(
                trace_id=trace["id"],
                conversation_id=conversation["id"],
                message_db_id=msg["id"],
                order_id=order_id,
                status=rules["final_status"].lower(),
                reply_text=reply.text,
                guard_verdict=reply.guard_verdict,
            )

    # --- Standard pipeline path ---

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
    # Refresh language after extraction (may have been updated)
    conn.row_factory = sqlite3.Row
    conv_refresh = conn.execute(
        "SELECT language FROM conversations WHERE id = ?", (conversation["id"],)
    ).fetchone()
    if conv_refresh:
        language = conv_refresh["language"]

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

            if any_ambiguous:
                pre_status = "CLARIFYING"
            else:
                pre_status = "DRAFT"

            order_row = repo.save_order(
                conn, buyer_id=buyer_id, conversation_id=conversation["id"], status=pre_status
            )
            order_id = order_row["id"]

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
                clarify_items = [
                    {"raw_name": it.get("raw_name", ""), "options": mr.candidates_with_scores[:5]}
                    for it, mr in zip(items, matches)
                    if mr.decision == "ambiguous"
                ]
                _update_conversation(conn, conversation["id"], "CLARIFYING", order_id,
                                     {"clarify_items": clarify_items})
                pipeline_status = "clarifying"
            else:
                # 6. Rules
                delivery_date = extraction.order_data.get("delivery_date")
                rules = _run_rules(order_id, buyer, order_items_payload, matched_items_db,
                                   delivery_date, conn)
                rules_trace = {
                    "stock": rules["stock"].explanation,
                    "scheme": rules["scheme"].explanation,
                    "credit": rules["credit"].explanation,
                    "mov": rules["mov"].explanation,
                    "route": rules["route"].explanation,
                    "threshold": rules["threshold"].explanation,
                    "escalation": rules["escalation"].explanation,
                }
                repo.update_order(
                    conn, order_id,
                    status=rules["final_status"],
                    gross_total=rules["gross_total"],
                    discount_amount=rules["discount_amount"],
                    net_total=rules["net_total"],
                    scheme_name=rules["scheme_name"],
                )

                if rules["final_status"] == "PENDING_APPROVAL":
                    repo.save_approval(
                        conn, order_id=order_id,
                        token=str(uuid.uuid4()),
                        reason=", ".join(rules["escalation"].reasons),
                        snapshot_json=json.dumps({
                            "gross_total": rules["gross_total"],
                            "net_total": rules["net_total"],
                        }),
                    )

                _update_conversation(conn, conversation["id"], rules["final_status"], order_id)
                pipeline_status = rules["final_status"].lower()
        else:
            pipeline_status = "received"

    # 7. Compose and guard reply
    class _PipelineStateForReply:
        pass

    _state = _PipelineStateForReply()
    _state.status = pipeline_status  # type: ignore[attr-defined]
    _state.matches = matches  # type: ignore[attr-defined]
    _state.extraction = extraction  # type: ignore[attr-defined]

    reply: ReplyResult = compose_reply(_state, language, sie, conn, msg["id"])

    # 8. Persist outbound message
    _persist_outbound(conn, conversation["id"], reply.text, payload.from_)

    # 9. Trace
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
        "language": language,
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
        "guard": {"verdict": reply.guard_verdict, "reason": reply.guard_reason},
        "reply_text": reply.text,
    })

    trace = repo.save_trace(conn, message_id=msg["id"], order_id=order_id, trace_json=trace_data)

    return PipelineResult(
        trace_id=trace["id"],
        conversation_id=conversation["id"],
        message_db_id=msg["id"],
        order_id=order_id,
        status=pipeline_status,
        reply_text=reply.text,
        guard_verdict=reply.guard_verdict,
        perception=perception,
        extraction=extraction,
        matches=matches,
    )
