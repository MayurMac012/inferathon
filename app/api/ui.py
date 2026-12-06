"""
Task 10 -- Simulator UI routes (Jinja2 + HTMX).

All routes here return HTML. JSON API routes in webhook.py / orders.py /
approvals.py are UNCHANGED so existing tests remain green.

Routes:
  GET  /              -> main simulator page (index.html)
  POST /ui/send       -> HTMX: process a message, return chat + trace HTML partials
  GET  /ui/approvals  -> HTMX: load pending approvals tab content
  POST /ui/approvals/{id}/approve -> HTMX: approve, return updated queue row
  POST /ui/approvals/{id}/reject  -> HTMX: reject, return updated queue row
  GET  /ui/orders/{order_id}      -> HTMX: load order detail panel
  GET  /ui/trace/{trace_id}       -> HTMX: load full reasoning trace panel
"""

from __future__ import annotations

import base64
import json
import sqlite3
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

router = APIRouter()

TEMPLATES_DIR = Path(__file__).parent.parent.parent / "web"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _get_conn() -> sqlite3.Connection:
    from app.main import get_db
    return get_db()


# ---------------------------------------------------------------------------
# GET /  -> main page
# ---------------------------------------------------------------------------

@router.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row

    buyers = [
        dict(r) for r in conn.execute(
            "SELECT id, name, phone, route_id FROM buyers ORDER BY name LIMIT 50"
        ).fetchall()
    ]

    conversations = []
    for row in conn.execute(
        "SELECT c.id, c.buyer_phone, c.state, c.language, c.updated_at "
        "FROM conversations c ORDER BY c.updated_at DESC LIMIT 10"
    ).fetchall():
        d = dict(row)
        last_msg = conn.execute(
            "SELECT body, direction FROM messages WHERE conversation_id = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (d["id"],),
        ).fetchone()
        d["last_message"] = dict(last_msg) if last_msg else None
        conversations.append(d)

    pending_count = conn.execute(
        "SELECT COUNT(*) FROM approvals WHERE decided_at IS NULL"
    ).fetchone()[0]

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "buyers": buyers,
            "conversations": conversations,
            "pending_approval_count": pending_count,
        },
    )


# ---------------------------------------------------------------------------
# POST /ui/send  -> HTMX: send a message, return chat bubble + trace HTML
# ---------------------------------------------------------------------------

@router.post("/ui/send", response_class=HTMLResponse)
async def ui_send(
    request: Request,
    phone: str = Form(...),
    message_type: str = Form(default="text"),
    body: str = Form(default=""),
    file: UploadFile = File(default=None),
) -> HTMLResponse:
    from app.agent.pipeline import run
    from app.api.webhook import MediaRef, WhatsAppPayload

    conn = _get_conn()

    media_ref = None
    if file and file.filename and message_type in ("audio", "image", "document"):
        file_bytes = await file.read()
        b64 = base64.b64encode(file_bytes).decode()
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        fmt_map = {"ogg": "ogg", "mp3": "ogg", "jpg": "jpeg", "jpeg": "jpeg",
                   "png": "jpeg", "pdf": "pdf"}
        fmt = fmt_map.get(ext, ext)
        media_ref = MediaRef(data=b64, format=fmt)

    payload_data = {
        "from": phone,
        "message_id": f"ui_{uuid.uuid4().hex[:12]}",
        "timestamp": 1700000000,
        "type": message_type,
        "body": body or None,
        "media_ref": media_ref,
    }
    payload = WhatsAppPayload(**payload_data)

    result = run(payload, conn)

    trace_data: dict = {}
    if result.trace_id:
        conn.row_factory = sqlite3.Row
        trace_row = conn.execute(
            "SELECT trace_json FROM agent_traces WHERE id = ?", (result.trace_id,)
        ).fetchone()
        if trace_row:
            try:
                trace_data = json.loads(trace_row["trace_json"])
            except (json.JSONDecodeError, TypeError):
                trace_data = {}

    return templates.TemplateResponse(
        request=request,
        name="partials/chat_and_trace.html",
        context={
            "inbound_body": body or f"[{message_type} message]",
            "reply_text": result.reply_text,
            "status": result.status,
            "order_id": result.order_id,
            "trace_id": result.trace_id,
            "trace": trace_data,
        },
    )


# ---------------------------------------------------------------------------
# GET /ui/approvals  -> HTMX: approval queue tab content
# ---------------------------------------------------------------------------

@router.get("/ui/approvals", response_class=HTMLResponse)
async def ui_approvals(request: Request) -> HTMLResponse:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT a.*, o.buyer_id, o.net_total, o.gross_total, o.status as order_status "
        "FROM approvals a JOIN orders o ON a.order_id = o.id "
        "WHERE a.decided_at IS NULL ORDER BY a.created_at DESC"
    ).fetchall()

    approvals = []
    for row in rows:
        d = dict(row)
        try:
            d["snapshot"] = json.loads(d.get("snapshot_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            d["snapshot"] = {}
        buyer = conn.execute(
            "SELECT name, phone FROM buyers WHERE id = ?", (d["buyer_id"],)
        ).fetchone()
        d["buyer_name"] = buyer["name"] if buyer else d["buyer_id"]
        d["buyer_phone"] = buyer["phone"] if buyer else ""
        approvals.append(d)

    return templates.TemplateResponse(
        request=request,
        name="partials/approvals.html",
        context={"approvals": approvals},
    )


# ---------------------------------------------------------------------------
# POST /ui/approvals/{approval_id}/approve
# ---------------------------------------------------------------------------

@router.post("/ui/approvals/{approval_id}/approve", response_class=HTMLResponse)
async def ui_approve(request: Request, approval_id: str) -> HTMLResponse:
    from app.db import repositories as repo

    conn = _get_conn()
    appr = repo.get_approval(conn, approval_id)
    if appr is None:
        return HTMLResponse(
            f'<div class="text-red-500 p-2">Approval {approval_id!r} not found.</div>',
            status_code=404,
        )

    repo.update_approval(conn, approval_id, decided_by="owner")
    conn.execute(
        "UPDATE orders SET status = 'CONFIRMED', updated_at = datetime('now') WHERE id = ?",
        (appr["order_id"],),
    )
    conn.commit()

    return templates.TemplateResponse(
        request=request,
        name="partials/approval_row.html",
        context={
            "approval_id": approval_id,
            "decision": "approved",
            "order_id": appr["order_id"],
        },
    )


# ---------------------------------------------------------------------------
# POST /ui/approvals/{approval_id}/reject
# ---------------------------------------------------------------------------

@router.post("/ui/approvals/{approval_id}/reject", response_class=HTMLResponse)
async def ui_reject(request: Request, approval_id: str) -> HTMLResponse:
    from app.db import repositories as repo

    conn = _get_conn()
    appr = repo.get_approval(conn, approval_id)
    if appr is None:
        return HTMLResponse(
            f'<div class="text-red-500 p-2">Approval {approval_id!r} not found.</div>',
            status_code=404,
        )

    repo.update_approval(conn, approval_id, decided_by="owner")
    conn.execute(
        "UPDATE orders SET status = 'REJECTED', updated_at = datetime('now') WHERE id = ?",
        (appr["order_id"],),
    )
    conn.commit()

    return templates.TemplateResponse(
        request=request,
        name="partials/approval_row.html",
        context={
            "approval_id": approval_id,
            "decision": "rejected",
            "order_id": appr["order_id"],
        },
    )


# ---------------------------------------------------------------------------
# GET /ui/orders/{order_id}  -> HTMX: order detail panel
# ---------------------------------------------------------------------------

@router.get("/ui/orders/{order_id}", response_class=HTMLResponse)
async def ui_order_detail(request: Request, order_id: str) -> HTMLResponse:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row

    order_row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if order_row is None:
        return HTMLResponse(
            f'<div class="text-red-500 p-2">Order {order_id!r} not found.</div>',
            status_code=404,
        )

    order = dict(order_row)
    items = [
        dict(r) for r in conn.execute(
            "SELECT oi.*, c.name as sku_name FROM order_items oi "
            "LEFT JOIN catalog c ON oi.sku_id = c.id WHERE oi.order_id = ?",
            (order_id,),
        ).fetchall()
    ]

    buyer = conn.execute(
        "SELECT name, phone FROM buyers WHERE id = ?", (order["buyer_id"],)
    ).fetchone()

    return templates.TemplateResponse(
        request=request,
        name="partials/order_detail.html",
        context={
            "order": order,
            "items": items,
            "buyer": dict(buyer) if buyer else {},
        },
    )


# ---------------------------------------------------------------------------
# GET /ui/trace/{trace_id}  -> HTMX: full reasoning trace panel
# ---------------------------------------------------------------------------

@router.get("/ui/trace/{trace_id}", response_class=HTMLResponse)
async def ui_trace(request: Request, trace_id: str) -> HTMLResponse:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row

    row = conn.execute(
        "SELECT * FROM agent_traces WHERE id = ?", (trace_id,)
    ).fetchone()
    if row is None:
        return HTMLResponse(
            f'<div class="text-red-500 p-2">Trace {trace_id!r} not found.</div>',
            status_code=404,
        )

    t = dict(row)
    try:
        trace = json.loads(t["trace_json"])
    except (json.JSONDecodeError, TypeError):
        trace = {}

    return templates.TemplateResponse(
        request=request,
        name="partials/trace_panel.html",
        context={"trace": trace, "trace_id": trace_id},
    )
