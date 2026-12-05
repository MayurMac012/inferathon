"""
Task 7.1 -- Reply composition, language adaptation, and guardrail.

compose_reply(pipeline_result, language, sie, conn) -> ReplyResult

Steps:
  1. Build a deterministic draft string from pipeline state
     (matched items, partial fills, scheme, holds, clarification options).
     Never invent prices, SKUs, or confirmations beyond what the rules returned.
  2. For hinglish / marathi: call sie.generate_reply(draft, language) to
     adapt tone/script while preserving factual content.
  3. Run the final text through sie.guard().
  4. If verdict == UNSAFE: replace with language-appropriate fallback, log
     the violation in agent_traces.
  5. Return ReplyResult(text, guard_verdict, guard_reason, model_used, adapted).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from app.services.sie_client import SIEClient

# ---------------------------------------------------------------------------
# Fallback messages per language (safe, neutral, deterministic)
# ---------------------------------------------------------------------------
_FALLBACK: dict[str, str] = {
    "hinglish": "Kripaya thodi der mein dobara try karein. (Please try again shortly.)",
    "marathi":  "Krupaya thodi vel naanter puna praytna kara.",
    "english":  "We are unable to process your request right now. Please try again shortly.",
}

CONFIRMATION_TOKENS = frozenset({
    "yes", "haan", "han", "ho", "confirm", "ok", "okay",
    "ha", "haa", "done", "sure", "theek", "thik",
})


@dataclass
class ReplyResult:
    text: str
    guard_verdict: str          # "SAFE" | "UNSAFE"
    guard_reason: str
    model_used: str
    adapted: bool               # True if generate_reply was called
    draft: str                  # original deterministic draft (before adaptation)


def _build_draft(pipeline_status: str, pipeline_result: Any) -> str:
    """
    Build a deterministic reply string from the pipeline result.
    Does not call any SIE method.
    """
    status = pipeline_status.upper()

    if status == "CLARIFYING":
        # Build clarification question from context
        clarify_items = []
        if hasattr(pipeline_result, "extraction") and pipeline_result.extraction:
            pass  # context comes from pipeline_result directly

        # Pull clarify_items from matches
        matches = getattr(pipeline_result, "matches", [])
        extraction = getattr(pipeline_result, "extraction", None)
        items = []
        if extraction and extraction.order_data:
            items = extraction.order_data.get("items", [])

        lines = ["Aapke order mein kuch items unclear hain. Please select:"]
        for i, (item, match) in enumerate(zip(items, matches)):
            if match.decision == "ambiguous":
                raw = item.get("raw_name", "")
                options = match.candidates_with_scores[:3]
                opt_lines = [
                    f"  {j+1}. {opt.get('name', '')} (score: {opt.get('score', 0):.2f})"
                    for j, opt in enumerate(options)
                ]
                lines.append(f"Item: '{raw}'")
                lines.extend(opt_lines)
        return "\n".join(lines)

    if status == "REJECTED":
        return "Sorry, aapka order process nahi ho saka. MOV (minimum order value) meet nahi hua. Dobara try karein."

    if status == "PENDING_APPROVAL":
        return (
            "Aapka order received hua hai aur owner approval ke liye bheja gaya hai. "
            "Confirm hone par aapko message milega."
        )

    if status == "DRAFT":
        matches = getattr(pipeline_result, "matches", [])
        extraction = getattr(pipeline_result, "extraction", None)
        items = []
        if extraction and extraction.order_data:
            items = extraction.order_data.get("items", [])

        lines = ["Order summary:"]
        for item, match in zip(items, matches):
            raw = item.get("raw_name", "")
            qty = item.get("qty", item.get("qty_requested", "?"))
            if match.decision == "matched":
                lines.append(f"  - {raw} x{qty}: matched (confidence {match.confidence:.2f})")
            elif match.decision == "no_match":
                lines.append(f"  - {raw}: item nahi mila catalog mein.")
            else:
                lines.append(f"  - {raw}: unclear.")
        lines.append("Order confirm karne ke liye 'confirm' type karein.")
        return "\n".join(lines)

    # Default / received / unknown
    return "Aapka message mil gaya. Hum process kar rahe hain."


def compose_reply(
    pipeline_result: Any,
    language: str,
    sie: SIEClient,
    conn: sqlite3.Connection,
    message_id: str | None = None,
) -> ReplyResult:
    """
    Compose, adapt, and guard-check the outbound reply.

    Parameters
    ----------
    pipeline_result : PipelineResult from pipeline.run()
    language        : "hinglish" | "marathi" | "english"
    sie             : SIEClient instance
    conn            : active SQLite connection (for logging unsafe verdicts)
    message_id      : DB id of the inbound message row (for trace logging)
    """
    status = getattr(pipeline_result, "status", "received")
    draft = _build_draft(status, pipeline_result)

    # Adapt tone for hinglish / marathi
    adapted = False
    model_used = "none"
    final_text = draft

    if language in ("hinglish", "marathi"):
        gen = sie.generate_reply(draft, language)
        final_text = gen.get("text", draft)
        model_used = gen.get("model", "")
        adapted = True

    # Guard check
    guard_result = sie.guard(final_text)
    verdict = guard_result.get("verdict", "SAFE")
    reason = guard_result.get("reason", "")

    if verdict == "UNSAFE":
        # Log violation
        if message_id and conn:
            try:
                from app.db import repositories as repo
                log_trace = json.dumps({
                    "event": "guard_unsafe",
                    "draft": final_text,
                    "reason": reason,
                    "language": language,
                })
                repo.save_trace(conn, message_id=message_id, trace_json=log_trace)
            except Exception:
                pass  # never crash on logging failure

        # Substitute safe fallback
        final_text = _FALLBACK.get(language, _FALLBACK["english"])
        model_used = "fallback"

    return ReplyResult(
        text=final_text,
        guard_verdict=verdict,
        guard_reason=reason,
        model_used=model_used,
        adapted=adapted,
        draft=draft,
    )
