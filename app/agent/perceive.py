"""
Task 4.1 -- Perception layer.

Dispatches inbound messages to the correct SIE method based on type,
returns a PerceptionResult dataclass, and updates messages.body with
the perceived text so the rest of the pipeline always works on plain text.

If a media message arrives with media_ref=None (e.g. in tests that do not
supply media), the function returns empty text gracefully instead of raising.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any

from app.services.sie_client import SIEClient


@dataclass
class PerceptionResult:
    text: str
    model_used: str
    raw_output: dict[str, Any] = field(default_factory=dict)
    message_type: str = "text"


def perceive(
    message_type: str,
    body: str | None,
    media_ref: Any | None,
    sie: SIEClient,
) -> PerceptionResult:
    """
    Convert a raw inbound message into plain text.

    Parameters
    ----------
    message_type : "text" | "audio" | "image" | "document"
    body         : pre-existing text body (used as-is for type=text)
    media_ref    : object with .data (base64 str) and .format (str), or None
    sie          : SIEClient instance

    Returns
    -------
    PerceptionResult with .text populated
    """
    if message_type == "text":
        return PerceptionResult(
            text=body or "",
            model_used="passthrough",
            raw_output={},
            message_type="text",
        )

    # All non-text types require media bytes
    if media_ref is None:
        # Graceful degradation: no bytes available, return empty text
        return PerceptionResult(
            text="",
            model_used="none",
            raw_output={"warning": "media_ref is None"},
            message_type=message_type,
        )

    # Decode base64 → bytes
    try:
        raw_bytes = base64.b64decode(media_ref.data)
    except Exception as exc:
        return PerceptionResult(
            text="",
            model_used="none",
            raw_output={"error": str(exc)},
            message_type=message_type,
        )

    fmt = getattr(media_ref, "format", "")

    if message_type == "audio":
        result = sie.transcribe(raw_bytes, fmt or "ogg")
        return PerceptionResult(
            text=result.get("text", ""),
            model_used=result.get("model", ""),
            raw_output=result.get("raw", {}),
            message_type="audio",
        )

    if message_type == "image":
        result = sie.parse_image(raw_bytes, fmt or "jpeg")
        return PerceptionResult(
            text=result.get("markdown", ""),
            model_used=result.get("model", ""),
            raw_output=result.get("raw", {}),
            message_type="image",
        )

    if message_type == "document":
        result = sie.parse_document(raw_bytes, fmt or "pdf")
        return PerceptionResult(
            text=result.get("markdown", ""),
            model_used=result.get("model", ""),
            raw_output=result.get("raw", {}),
            message_type="document",
        )

    # Unknown type — pass through body unchanged
    return PerceptionResult(
        text=body or "",
        model_used="passthrough",
        raw_output={},
        message_type=message_type,
    )
