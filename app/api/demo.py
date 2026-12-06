"""
Task 12.2 -- GET /demo/run endpoint and demo results partial.

Runs the five demo cases in-process (SIE_MODE=mock) and returns an
HTML partial for display in the simulator UI.
All existing JSON API routes are unaffected.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import uuid
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

router = APIRouter(prefix="/demo")

TEMPLATES_DIR = Path(__file__).parent.parent.parent / "web"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _get_conn() -> sqlite3.Connection:
    from app.main import get_db
    return get_db()


def _text_payload(phone: str, body: str):
    class _P:
        from_ = phone
        message_id = f"demo_{uuid.uuid4().hex[:10]}"
        timestamp = 1700000000
        type = "text"
        media_ref = None

        def model_dump_json(self, **kw):
            return json.dumps({
                "from": self.from_, "message_id": self.message_id,
                "type": self.type, "body": self.body,
                "timestamp": self.timestamp,
            })

    p = _P()
    p.body = body
    return p


def _media_payload(phone: str, msg_type: str, fmt: str):
    class _MR:
        def __init__(self):
            self.data = base64.b64encode(b"\x00").decode()
            self.format = fmt

    class _P:
        from_ = phone
        message_id = f"demo_{uuid.uuid4().hex[:10]}"
        timestamp = 1700000000
        body = None

        def model_dump_json(self, **kw):
            return json.dumps({
                "from": self.from_, "message_id": self.message_id,
                "type": self.type, "timestamp": self.timestamp,
            })

    p = _P()
    p.type = msg_type
    p.media_ref = _MR()
    return p


def _run_demo_cases(conn: sqlite3.Connection) -> list[dict]:
    """Run all five demo cases and return a list of result dicts for templating."""
    from app.agent.pipeline import run as pipeline_run

    # Look up seeded buyers; fall back gracefully if DB not seeded
    def _buyer_phone(route: str, fallback: str = "+919876543201") -> str:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT phone FROM buyers WHERE route_id = ? LIMIT 1", (route,)
        ).fetchone()
        return row["phone"] if row else fallback

    results = []

    # Case 1: Hinglish messy reference
    phone1 = _buyer_phone("nashik_city")
    r1 = pipeline_run(_text_payload(phone1, "tel 15L bhej do ASAP — Maggi 10 box bhi"), conn)
    results.append({
        "case_num": 1,
        "title": "Hinglish messy reference matched",
        "input": "tel 15L bhej do ASAP — Maggi 10 box bhi",
        "language": r1.extraction.language if r1.extraction else "hinglish",
        "intent": r1.extraction.intent if r1.extraction else "—",
        "status": r1.status,
        "order_id": r1.order_id,
        "trace_id": r1.trace_id,
        "guard_verdict": r1.guard_verdict,
        "reply_text": r1.reply_text,
    })

    # Case 2: Marathi voice note
    phone2 = _buyer_phone("nashik_city")
    r2 = pipeline_run(_media_payload(phone2, "audio", "ogg"), conn)
    results.append({
        "case_num": 2,
        "title": "Marathi voice note (audio)",
        "input": "[Audio: Marathi voice note]",
        "language": r2.extraction.language if r2.extraction else "marathi",
        "intent": r2.extraction.intent if r2.extraction else "—",
        "status": r2.status,
        "order_id": r2.order_id,
        "trace_id": r2.trace_id,
        "guard_verdict": r2.guard_verdict,
        "reply_text": r2.reply_text,
    })

    # Case 3: Handwritten chit image
    phone3 = _buyer_phone("nashik_road")
    r3 = pipeline_run(_media_payload(phone3, "image", "jpeg"), conn)
    results.append({
        "case_num": 3,
        "title": "Handwritten chit image (OCR)",
        "input": "[Image: handwritten chit]",
        "language": r3.extraction.language if r3.extraction else "hinglish",
        "intent": r3.extraction.intent if r3.extraction else "—",
        "status": r3.status,
        "order_id": r3.order_id,
        "trace_id": r3.trace_id,
        "guard_verdict": r3.guard_verdict,
        "reply_text": r3.reply_text,
    })

    # Case 4: Ambiguous item (patch rerank to ambiguous fixture)
    import tests.fixtures.sie_mocks as mocks
    original_rerank = mocks._RERANK["_default"]
    mocks._RERANK["_default"] = mocks._RERANK["ambiguous"]
    try:
        phone4 = _buyer_phone("sinnar")
        r4 = pipeline_run(_text_payload(phone4, "sunflower oil chahiye"), conn)
    finally:
        mocks._RERANK["_default"] = original_rerank
    results.append({
        "case_num": 4,
        "title": "Ambiguous item — agent clarifies, never guesses",
        "input": "sunflower oil chahiye",
        "language": r4.extraction.language if r4.extraction else "hinglish",
        "intent": r4.extraction.intent if r4.extraction else "—",
        "status": r4.status,
        "order_id": r4.order_id,
        "trace_id": r4.trace_id,
        "guard_verdict": r4.guard_verdict,
        "reply_text": r4.reply_text,
    })

    # Case 5: Overdue credit — look up BUY004's phone
    conn.row_factory = sqlite3.Row
    buy4_row = conn.execute("SELECT phone FROM buyers WHERE id = 'BUY004'").fetchone()
    phone5 = buy4_row["phone"] if buy4_row else _buyer_phone("nashik_road")
    r5 = pipeline_run(_text_payload(phone5, "Maggi 10 box aur Surf Excel 5 packet"), conn)
    results.append({
        "case_num": 5,
        "title": "Overdue credit — order held for owner approval",
        "input": "Maggi 10 box aur Surf Excel 5 packet",
        "language": r5.extraction.language if r5.extraction else "hinglish",
        "intent": r5.extraction.intent if r5.extraction else "—",
        "status": r5.status,
        "order_id": r5.order_id,
        "trace_id": r5.trace_id,
        "guard_verdict": r5.guard_verdict,
        "reply_text": r5.reply_text,
    })

    return results


@router.get("/run", response_class=HTMLResponse)
async def demo_run(request: Request) -> HTMLResponse:
    """Run all five demo cases and return an HTML partial."""
    conn = _get_conn()
    cases = _run_demo_cases(conn)
    return templates.TemplateResponse(
        request=request,
        name="partials/demo_results.html",
        context={"cases": cases},
    )
