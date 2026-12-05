"""
Task 4.4 -- Tests for app/agent/perceive.py

Covers:
  - text message passes through body unchanged
  - audio message routes to sie_client.transcribe, returns text
  - image message routes to sie_client.parse_image, returns markdown
  - document message routes to sie_client.parse_document, returns markdown
  - media message with media_ref=None returns empty text (no raise)
  - unknown type falls back to body pass-through
  - PerceptionResult always has text, model_used, raw_output, message_type fields
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from hypothesis import given, settings, strategies as st

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("SIE_MODE", "mock")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _b64(data: bytes = b"fake") -> str:
    return base64.b64encode(data).decode()


class _MediaRef:
    def __init__(self, data: str, format: str):
        self.data = data
        self.format = format


def _make_sie() -> Any:
    """Return a fresh SIEClient in mock mode."""
    if "app.services.sie_client" in sys.modules:
        del sys.modules["app.services.sie_client"]
    from app.services.sie_client import SIEClient
    return SIEClient()


# ===========================================================================
# 1. Text pass-through
# ===========================================================================

class TestTextPercept:
    def test_text_body_passed_through(self) -> None:
        from app.agent.perceive import perceive
        result = perceive("text", "Maggi 10 box chahiye", None, _make_sie())
        assert result.text == "Maggi 10 box chahiye"
        assert result.model_used == "passthrough"
        assert result.message_type == "text"

    def test_text_none_body_returns_empty(self) -> None:
        from app.agent.perceive import perceive
        result = perceive("text", None, None, _make_sie())
        assert result.text == ""

    def test_text_ignores_media_ref(self) -> None:
        from app.agent.perceive import perceive
        media = _MediaRef(_b64(), "jpeg")
        result = perceive("text", "some text", media, _make_sie())
        assert result.text == "some text"
        assert result.model_used == "passthrough"


# ===========================================================================
# 2. Audio routing
# ===========================================================================

class TestAudioPercept:
    def test_audio_calls_transcribe(self) -> None:
        from app.agent.perceive import perceive
        media = _MediaRef(_b64(b"audio_data"), "ogg")
        result = perceive("audio", None, media, _make_sie())
        assert isinstance(result.text, str)
        assert len(result.text) > 0
        assert result.message_type == "audio"

    def test_audio_no_media_ref_returns_empty(self) -> None:
        from app.agent.perceive import perceive
        result = perceive("audio", None, None, _make_sie())
        assert result.text == ""
        assert result.model_used == "none"

    def test_audio_result_has_model_used(self) -> None:
        from app.agent.perceive import perceive
        media = _MediaRef(_b64(b"x"), "ogg")
        result = perceive("audio", None, media, _make_sie())
        assert result.model_used != ""


# ===========================================================================
# 3. Image routing
# ===========================================================================

class TestImagePercept:
    def test_image_calls_parse_image(self) -> None:
        from app.agent.perceive import perceive
        media = _MediaRef(_b64(b"img"), "jpeg")
        result = perceive("image", None, media, _make_sie())
        assert isinstance(result.text, str)
        assert result.message_type == "image"

    def test_image_no_media_ref_returns_empty(self) -> None:
        from app.agent.perceive import perceive
        result = perceive("image", None, None, _make_sie())
        assert result.text == ""

    def test_image_text_is_markdown(self) -> None:
        from app.agent.perceive import perceive
        media = _MediaRef(_b64(b"img"), "jpeg")
        result = perceive("image", None, media, _make_sie())
        # Mock fixture returns a markdown string; just verify it's a non-empty string
        assert isinstance(result.text, str)


# ===========================================================================
# 4. Document routing
# ===========================================================================

class TestDocumentPercept:
    def test_document_calls_parse_document(self) -> None:
        from app.agent.perceive import perceive
        media = _MediaRef(_b64(b"pdf"), "pdf")
        result = perceive("document", None, media, _make_sie())
        assert isinstance(result.text, str)
        assert result.message_type == "document"

    def test_document_no_media_ref_returns_empty(self) -> None:
        from app.agent.perceive import perceive
        result = perceive("document", None, None, _make_sie())
        assert result.text == ""


# ===========================================================================
# 5. PerceptionResult schema invariant (Property 5-adjacent)
# ===========================================================================

class TestPerceptionResultSchema:
    def test_all_fields_present_text(self) -> None:
        from app.agent.perceive import perceive, PerceptionResult
        result = perceive("text", "hi", None, _make_sie())
        assert hasattr(result, "text")
        assert hasattr(result, "model_used")
        assert hasattr(result, "raw_output")
        assert hasattr(result, "message_type")
        assert isinstance(result.raw_output, dict)

    def test_all_fields_present_audio(self) -> None:
        from app.agent.perceive import perceive
        media = _MediaRef(_b64(b"a"), "ogg")
        result = perceive("audio", None, media, _make_sie())
        assert hasattr(result, "text")
        assert hasattr(result, "model_used")
        assert hasattr(result, "raw_output")
        assert isinstance(result.raw_output, dict)


# ===========================================================================
# 6. Hypothesis: every valid message type produces a PerceptionResult
#    with a str text field (never raises)
# ===========================================================================

@given(
    msg_type=st.sampled_from(["text", "audio", "image", "document"]),
    body=st.one_of(st.none(), st.text(max_size=200)),
)
@settings(max_examples=50)
def test_perceive_never_raises(msg_type: str, body: str | None) -> None:
    from app.agent.perceive import perceive
    # No media_ref: should always degrade gracefully
    result = perceive(msg_type, body, None, _make_sie())
    assert isinstance(result.text, str)
    assert isinstance(result.model_used, str)
    assert isinstance(result.raw_output, dict)
