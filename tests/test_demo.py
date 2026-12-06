"""
Task 12 -- Lightweight tests for the demo endpoint and script.

Verifies:
  - GET /demo/run returns HTTP 200 with HTML content.
  - The HTML contains all five case numbers.
  - scripts/demo.py main() runs without raising (uses :memory: DB).
"""

from __future__ import annotations

import os
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("SIE_MODE", "mock")
os.environ.setdefault("WHATSAPP_MODE", "mock")
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "test_token_123")

from app.db.schema import create_schema


def _make_app_conn():
    from fastapi import FastAPI
    from app.api.webhook import router as webhook_router
    from app.api.orders import router as orders_router
    from app.api.approvals import router as approvals_router
    from app.api.ui import router as ui_router
    from app.api.demo import router as demo_router

    _conn = sqlite3.connect(":memory:", check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    create_schema(_conn)

    # Seed buyers + policies so demo cases can find buyer phones
    from scripts.seed import (
        seed_catalog, seed_stock, seed_buyers,
        seed_credit_ledger, seed_policies, _wipe,
    )
    _wipe(_conn)
    seed_catalog(_conn)
    seed_stock(_conn)
    seed_buyers(_conn)
    seed_credit_ledger(_conn)
    seed_policies(_conn)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        import app.main as m
        m._conn = _conn
        yield
        m._conn = None

    app = FastAPI(lifespan=lifespan)
    app.include_router(webhook_router)
    app.include_router(orders_router)
    app.include_router(approvals_router)
    app.include_router(demo_router)
    app.include_router(ui_router)
    return app, _conn


@pytest.fixture(scope="module")
def demo_client():
    app, conn = _make_app_conn()
    with TestClient(app) as c:
        yield c


class TestDemoEndpoint:
    def test_demo_run_returns_200(self, demo_client):
        resp = demo_client.get("/demo/run")
        assert resp.status_code == 200

    def test_demo_run_returns_html(self, demo_client):
        resp = demo_client.get("/demo/run")
        assert "text/html" in resp.headers.get("content-type", "")

    def test_demo_run_contains_five_cases(self, demo_client):
        resp = demo_client.get("/demo/run")
        text = resp.text
        for n in range(1, 6):
            assert str(n) in text, f"Case {n} not found in demo output"

    def test_demo_run_contains_case_titles(self, demo_client):
        resp = demo_client.get("/demo/run")
        # At least one of the case title keywords must appear
        assert any(kw in resp.text for kw in [
            "Hinglish", "voice note", "image", "Ambiguous", "credit", "demo"
        ])


class TestDemoScript:
    def test_demo_script_runs_without_error(self):
        """scripts/demo.py main() should complete without raising."""
        from scripts.demo import main
        # Uses :memory: so no file is left behind
        main(":memory:")
