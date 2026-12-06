r"""
Task 12.1 -- Demo runner: five labelled showcase cases.

Runs entirely with SIE_MODE=mock and WHATSAPP_MODE=mock (no network calls).
Seeds a temporary in-memory database, runs five cases against the pipeline,
and prints a readable summary for each.

Usage:
    cd d:\luma
    .venv\Scripts\python scripts\demo.py [--db PATH]
    .venv\Scripts\python scripts\demo.py --db :memory:

Cases:
  1. Hinglish messy reference matched
  2. Marathi voice note fixture
  3. Handwritten chit image
  4. Ambiguous item -- agent asks rather than guesses
  5. Overdue-credit order held for owner approval
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sqlite3
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

os.environ["SIE_MODE"] = "mock"
os.environ["WHATSAPP_MODE"] = "mock"

from app.db.schema import create_schema
from app.agent.pipeline import run as pipeline_run
from scripts.seed import (
    seed_catalog, seed_stock, seed_buyers,
    seed_credit_ledger, seed_policies, _wipe, BUYERS,
)


# ---------------------------------------------------------------------------
# DB setup
# ---------------------------------------------------------------------------

def _setup_db(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    create_schema(conn)
    _wipe(conn)
    seed_catalog(conn)
    seed_stock(conn)
    seed_buyers(conn)
    seed_credit_ledger(conn)
    seed_policies(conn)
    return conn


# ---------------------------------------------------------------------------
# Payload factories
# ---------------------------------------------------------------------------

def _text_payload(phone: str, body: str):
    class _P:
        from_ = phone
        message_id = f"demo_{uuid.uuid4().hex[:10]}"
        timestamp = 1700000000
        type = "text"
        media_ref = None

        def model_dump_json(self, **kw):
            return json.dumps({
                "from": self.from_,
                "message_id": self.message_id,
                "type": self.type,
                "body": self.body,
                "timestamp": self.timestamp,
            })

    p = _P()
    p.body = body
    return p


def _media_payload(phone: str, msg_type: str, fmt: str, data: bytes = b"\x00"):
    class _MediaRef:
        def __init__(self, d, f):
            self.data = base64.b64encode(d).decode()
            self.format = f

    class _P:
        from_ = phone
        message_id = f"demo_{uuid.uuid4().hex[:10]}"
        timestamp = 1700000000
        body = None

        def model_dump_json(self, **kw):
            return json.dumps({
                "from": self.from_,
                "message_id": self.message_id,
                "type": self.type,
                "timestamp": self.timestamp,
            })

    p = _P()
    p.type = msg_type
    p.media_ref = _MediaRef(data, fmt)
    return p


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

SEP = "─" * 72


def _print_case(n: int, title: str, result, conn: sqlite3.Connection) -> None:
    print(f"\n{SEP}")
    print(f"  Case {n}: {title}")
    print(SEP)
    print(f"  Status        : {result.status}")
    print(f"  Order ID      : {result.order_id or '—'}")
    print(f"  Trace ID      : {result.trace_id}")
    print(f"  Guard verdict : {result.guard_verdict}")
    print(f"  Reply text    : {result.reply_text[:120] or '(empty)'}")

    if result.order_id:
        conn.row_factory = sqlite3.Row
        order = conn.execute(
            "SELECT status, net_total, scheme_name FROM orders WHERE id = ?",
            (result.order_id,),
        ).fetchone()
        if order:
            print(f"  Order status  : {order['status']}")
            print(f"  Net total     : ₹{order['net_total']:.2f}")
            if order["scheme_name"]:
                print(f"  Scheme applied: {order['scheme_name']}")

        items = conn.execute(
            "SELECT raw_name, match_decision, qty_confirmed, sku_id "
            "FROM order_items WHERE order_id = ?",
            (result.order_id,),
        ).fetchall()
        if items:
            print("  Items:")
            for it in items:
                d = dict(it)
                print(f"    • {d['raw_name'][:40]:<40}  "
                      f"decision={d['match_decision'] or '—':<10}  "
                      f"qty_confirmed={d['qty_confirmed']}")

    if result.extraction:
        print(f"  Intent        : {result.extraction.intent}  "
              f"(confidence {result.extraction.confidence:.0%})")
        print(f"  Language      : {result.extraction.language}")

    # Trace rule checks
    conn.row_factory = sqlite3.Row
    trace_row = conn.execute(
        "SELECT trace_json FROM agent_traces WHERE id = ?", (result.trace_id,)
    ).fetchone()
    if trace_row:
        trace = json.loads(trace_row["trace_json"] or "{}")
        rules = trace.get("rules", {})
        if rules:
            print("  Rule checks:")
            for name, explanation in rules.items():
                # Truncate long explanations
                short = str(explanation)[:90]
                print(f"    [{name}] {short}")


# ---------------------------------------------------------------------------
# Demo cases
# ---------------------------------------------------------------------------

def run_case_1(conn: sqlite3.Connection) -> None:
    """Case 1: Hinglish messy reference matched."""
    buyer = next(b for b in BUYERS if b[3] == "nashik_city")
    phone = buyer[2]
    payload = _text_payload(phone, "tel 15L bhej do ASAP bhai — Maggi bhi 10 box")
    result = pipeline_run(payload, conn)
    _print_case(1, "Hinglish messy reference matched", result, conn)


def run_case_2(conn: sqlite3.Connection) -> None:
    """Case 2: Marathi voice note fixture (audio type)."""
    # Use the Marathi-speaking buyer from seed
    buyer = next(b for b in BUYERS if b[1] == "Patil Provision Store")
    phone = buyer[2]
    payload = _media_payload(phone, "audio", "ogg")
    result = pipeline_run(payload, conn)
    _print_case(2, "Marathi voice note (audio)", result, conn)


def run_case_3(conn: sqlite3.Connection) -> None:
    """Case 3: Handwritten chit image (image type)."""
    buyer = next(b for b in BUYERS if b[3] == "nashik_road")
    phone = buyer[2]
    payload = _media_payload(phone, "image", "jpeg")
    result = pipeline_run(payload, conn)
    _print_case(3, "Handwritten chit image (OCR)", result, conn)


def run_case_4(conn: sqlite3.Connection) -> None:
    """Case 4: Ambiguous item -- agent asks rather than guesses."""
    import tests.fixtures.sie_mocks as mocks
    original = mocks._RERANK["_default"]
    mocks._RERANK["_default"] = mocks._RERANK["ambiguous"]
    try:
        buyer = next(b for b in BUYERS if b[3] == "sinnar")
        phone = buyer[2]
        payload = _text_payload(phone, "sunflower oil chahiye — which size best?")
        result = pipeline_run(payload, conn)
        _print_case(4, "Ambiguous item — agent clarifies", result, conn)
    finally:
        mocks._RERANK["_default"] = original


def run_case_5(conn: sqlite3.Connection) -> None:
    """Case 5: Overdue-credit order held for owner approval (BUY004)."""
    # BUY004 is seeded with overdue >30 days in seed_credit_ledger
    buyer = next(b for b in BUYERS if b[0] == "BUY004")
    phone = buyer[2]
    payload = _text_payload(phone, "Maggi 10 box aur Surf Excel 5 packet chahiye")
    result = pipeline_run(payload, conn)
    _print_case(5, "Overdue credit — held for approval", result, conn)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(db_path: str) -> None:
    print("\n" + "=" * 72)
    print("  Nashik Kirana AI — Order Desk Demo Runner")
    print("  SIE_MODE=mock | WHATSAPP_MODE=mock | No network calls")
    print("=" * 72)

    conn = _setup_db(db_path)
    print(f"\n  Database: {db_path}")
    print(f"  Catalog SKUs : {conn.execute('SELECT COUNT(*) FROM catalog').fetchone()[0]}")
    print(f"  Buyers       : {conn.execute('SELECT COUNT(*) FROM buyers').fetchone()[0]}")
    print(f"  Policies     : {conn.execute('SELECT COUNT(*) FROM policies').fetchone()[0]}")

    run_case_1(conn)
    run_case_2(conn)
    run_case_3(conn)
    run_case_4(conn)
    run_case_5(conn)

    print(f"\n{SEP}")
    print("  All five demo cases completed.")
    print(f"  Orders created: {conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0]}")
    print(f"  Messages logged: {conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0]}")
    print(f"  Traces saved:   {conn.execute('SELECT COUNT(*) FROM agent_traces').fetchone()[0]}")
    print(SEP + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the five Nashik AI demo cases.")
    parser.add_argument(
        "--db",
        default=":memory:",
        help="SQLite DB path (default: :memory: for a fresh demo DB).",
    )
    args = parser.parse_args()
    main(args.db)
