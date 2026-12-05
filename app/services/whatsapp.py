"""
Task 3.6 -- WhatsApp adapter (mock + Meta Cloud API).

Selected by WHATSAPP_MODE env var:
  mock  (default) -- stores outgoing message in DB, makes no HTTP calls
  live            -- calls Meta WhatsApp Cloud API

Use get_whatsapp_adapter() to obtain the correct instance.
"""

from __future__ import annotations

import json
import os
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any


class WhatsAppAdapter(ABC):
    @abstractmethod
    def send(self, to: str, text: str, conn: Any = None) -> None:
        """Send *text* to *to* (phone number string)."""


class MockWhatsAppAdapter(WhatsAppAdapter):
    """
    Stores every outgoing message as an 'outbound' row in the messages table.
    Does not make any network calls.
    """

    def send(self, to: str, text: str, conn: Any = None) -> None:
        if conn is None:
            return  # no DB in context — silently drop (e.g. during early startup)

        # Resolve or create conversation for this phone number
        from app.db import repositories as repo
        conv = repo.get_or_create_conversation(conn, to)

        repo.save_message(
            conn,
            conversation_id=conv["id"],
            message_id=f"mock_out_{uuid.uuid4().hex[:8]}",
            direction="outbound",
            type_="text",
            body=text,
        )


class MetaWhatsAppAdapter(WhatsAppAdapter):
    """
    Calls the Meta WhatsApp Cloud API.

    Requires env vars:
      WHATSAPP_ACCESS_TOKEN   -- Bearer token
      WHATSAPP_PHONE_NUMBER_ID -- Sending phone-number-id
    """

    def __init__(self) -> None:
        self._token = os.environ.get("WHATSAPP_ACCESS_TOKEN", "")
        self._phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
        self._api_url = (
            f"https://graph.facebook.com/v18.0/{self._phone_id}/messages"
        )

    def send(self, to: str, text: str, conn: Any = None) -> None:
        import httpx

        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": text},
        }
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        response = httpx.post(self._api_url, json=payload, headers=headers, timeout=10)
        response.raise_for_status()


def get_whatsapp_adapter() -> WhatsAppAdapter:
    """Return the adapter selected by WHATSAPP_MODE (mock|live)."""
    mode = os.environ.get("WHATSAPP_MODE", "mock").lower()
    if mode == "live":
        return MetaWhatsAppAdapter()
    return MockWhatsAppAdapter()
