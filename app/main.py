"""
Task 3.1 -- FastAPI application entry point.

Startup sequence:
  1. Load .env
  2. Open SQLite connection and run DDL (create_schema)
  3. Load ModelConfig (cached)
  4. Mount API routers
  5. Serve web/ as static files if the directory exists
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

load_dotenv()

from app.config import get_model_config
from app.db.schema import create_schema
from app.api.webhook import router as webhook_router
from app.api.orders import router as orders_router
from app.api.approvals import router as approvals_router

DB_PATH = os.environ.get("DB_PATH", "nashik_order_desk.db")
_conn: sqlite3.Connection | None = None


def get_db() -> sqlite3.Connection:
    """Return the module-level SQLite connection (opened at startup)."""
    if _conn is None:
        raise RuntimeError("Database not initialised — call startup first")
    return _conn


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _conn
    _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    create_schema(_conn)
    get_model_config()  # warm the cache and validate model IDs
    yield
    if _conn:
        _conn.close()
        _conn = None


app = FastAPI(
    title="Nashik Wholesale Kirana AI WhatsApp Order Desk",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(webhook_router)
app.include_router(orders_router)
app.include_router(approvals_router)

_web_dir = Path(__file__).parent.parent / "web"
if _web_dir.is_dir():
    app.mount("/", StaticFiles(directory=str(_web_dir), html=True), name="static")
