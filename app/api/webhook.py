"""
Tasks 3.2 + 3.3 -- WhatsApp webhook endpoints.

POST /webhook/whatsapp  -- inbound message ingestion
GET  /webhook/whatsapp  -- Meta webhook verification handshake
"""

from __future__ import annotations

import os
from typing import Literal

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

router = APIRouter()


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class MediaRef(BaseModel):
    data: str    # base64-encoded bytes
    format: str  # "ogg", "jpeg", "pdf", etc.


class WhatsAppPayload(BaseModel):
    from_: str = Field(alias="from")
    message_id: str
    timestamp: int | str
    type: Literal["text", "audio", "image", "document"]
    body: str | None = None
    media_ref: MediaRef | None = None

    model_config = {"populate_by_name": True}


class WebhookResponse(BaseModel):
    status: str
    order_id: str | None = None
    trace_id: str
    reply_text: str


# ---------------------------------------------------------------------------
# POST /webhook/whatsapp
# ---------------------------------------------------------------------------

@router.post("/webhook/whatsapp", response_model=WebhookResponse)
async def inbound_webhook(payload: WhatsAppPayload) -> WebhookResponse:
    """
    Receive an inbound WhatsApp-style message and run the agent pipeline.

    The full pipeline (perceive → extract → match → rules → guard → reply)
    is wired in here once Task 4+ modules exist. For now we return a stub
    response so the API layer and tests are green.
    """
    # TODO: wire app.agent.pipeline.run(payload) in Task 4
    return WebhookResponse(
        status="received",
        order_id=None,
        trace_id="trace_stub",
        reply_text="",
    )


# ---------------------------------------------------------------------------
# GET /webhook/whatsapp  -- Meta verification handshake
# ---------------------------------------------------------------------------

@router.get("/webhook/whatsapp")
async def verify_webhook(
    hub_mode: str = Query(alias="hub.mode"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
) -> PlainTextResponse:
    """
    Respond to Meta's webhook verification request.

    Returns HTTP 200 + challenge if hub.mode == "subscribe" and
    hub.verify_token matches WHATSAPP_VERIFY_TOKEN env var.
    Returns HTTP 403 otherwise.
    """
    expected_token = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
    if hub_mode == "subscribe" and hub_verify_token == expected_token:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    return PlainTextResponse(content="Forbidden", status_code=403)
