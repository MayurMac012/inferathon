r"""
Task 1.1 - SIE Model Availability Check
Instantiates SIEClient from env vars, calls list_models(), prints a table,
and writes sie_models_verified.json mapping each pipeline role to its confirmed model ID.

Usage:
    cd d:\luma
    .venv\Scripts\python scripts\check_sie_models.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROLE_CANDIDATES: dict[str, list[str]] = {
    "transcribe": [
        "openai/whisper-large-v3-turbo",
        "nvidia/parakeet-tdt-0.6b-v3",
    ],
    "ocr": [
        "lightonai/LightOnOCR-3-4B:markdown",
        "lightonai/LightOnOCR-3-4B",
        "lightonai/LightOnOCR-2-1B",
        "zai-org/GLM-OCR",
    ],
    "doc_parse": [
        "docling",
        "docling:ocr",
    ],
    "intent": [
        "fastino/GLiNER2.5-Decide",
        "urchade/gliner_multi-v2.1",
    ],
    "extract": [
        "urchade/gliner_multi-v2.1",
        "fastino/gliner2-large-v1",
    ],
    "embed": [
        "BAAI/bge-m3",
        "Qwen/Qwen3-Embedding-4B",
    ],
    "rerank": [
        "Qwen/Qwen3-Reranker-4B",
        "Qwen/Qwen3-Reranker-0.6B",
    ],
    "generate": [
        "Qwen/Qwen3.5-4B",
        "Qwen/Qwen3.8-27B-FP8",
    ],
    "guard": [
        "Qwen/Qwen3Guard-Gen-4B",
        "ibm-granite/granite-guardian-3.0-2b",
        "fastino/gliguard-LLMGuardrails-300M",
    ],
}

ROLE_LABELS: dict[str, str] = {
    "transcribe": "Speech-to-text (transcribe)",
    "ocr":        "Image OCR (extract)",
    "doc_parse":  "Document parse (extract)",
    "intent":     "Intent classification (extract)",
    "extract":    "Order entity extraction (extract)",
    "embed":      "Dense embedding (encode)",
    "rerank":     "Reranking (score)",
    "generate":   "Reply generation (generate)",
    "guard":      "Safety guardrail (generate)",
}

SIE_PRIMITIVE: dict[str, str] = {
    "transcribe": "transcribe",
    "ocr":        "extract",
    "doc_parse":  "extract",
    "intent":     "extract",
    "extract":    "extract",
    "embed":      "encode",
    "rerank":     "score",
    "generate":   "generate",
    "guard":      "generate",
}


def _extract_model_id(m: object) -> str:
    if isinstance(m, str):
        return m
    if isinstance(m, dict):
        return (
            m.get("id")
            or m.get("model_id")
            or m.get("name")
            or str(m)
        )
    return (
        getattr(m, "id", None)
        or getattr(m, "model_id", None)
        or getattr(m, "name", None)
        or str(m)
    )


def main() -> None:
    api_key = os.environ.get("SIE_API_KEY", "")
    base_url = os.environ.get("SIE_BASE_URL", "https://api.superlinked.com")

    if not api_key:
        print("ERROR: SIE_API_KEY is not set. Export it or add it to .env.", file=sys.stderr)
        sys.exit(1)

    try:
        from sie_sdk import SIEClient  # type: ignore[import]
    except ImportError:
        print("ERROR: sie-sdk is not installed. Run: pip install sie-sdk", file=sys.stderr)
        sys.exit(1)

    client = SIEClient(api_key=api_key, base_url=base_url)

    print(f"\nConnecting to SIE at {base_url} ...")
    try:
        raw_models = client.list_models()
    except Exception as exc:
        print(f"ERROR: list_models() failed: {exc}", file=sys.stderr)
        sys.exit(1)

    if raw_models:
        first = raw_models[0]
        if isinstance(first, dict):
            print(f"[debug] list_models() item keys: {list(first.keys())}")
        elif not isinstance(first, str):
            print(
                f"[debug] list_models() item type: {type(first).__name__}, "
                f"attrs: {vars(first) if hasattr(first, '__dict__') else dir(first)}"
            )

    available_set: set[str] = {_extract_model_id(m) for m in raw_models}
    available_set.discard("")

    print(f"Found {len(available_set)} models available in this tenant.\n")

    if not available_set:
        print("[debug] No model IDs could be extracted. Raw items:")
        for item in raw_models[:5]:
            print(f"  {item!r}")

    col_w = [30, 40, 12, 12]
    header = (
        f"{'Role':<{col_w[0]}} {'Confirmed Model ID':<{col_w[1]}} "
        f"{'SIE Primitive':<{col_w[2]}} {'Available':<{col_w[3]}}"
    )
    print(header)
    print("-" * sum(col_w))

    verified: dict[str, str] = {}
    missing_roles: list[str] = []

    for role, candidates in ROLE_CANDIDATES.items():
        chosen: str | None = None
        for candidate in candidates:
            if candidate in available_set:
                chosen = candidate
                break

        label = ROLE_LABELS[role]
        primitive = SIE_PRIMITIVE[role]
        status = "YES" if chosen else "NO (fallback)"
        display_model = chosen if chosen else candidates[0]
        print(f"{label:<{col_w[0]}} {display_model:<{col_w[1]}} {primitive:<{col_w[2]}} {status:<{col_w[3]}}")

        if chosen:
            verified[role] = chosen
        else:
            verified[role] = candidates[0]
            missing_roles.append(role)

    output_path = Path(__file__).parent.parent / "sie_models_verified.json"
    output_path.write_text(json.dumps(verified, indent=2), encoding="utf-8")
    print(f"\nWrote verified model IDs to: {output_path}")

    if missing_roles:
        print(
            f"\nWARNING: {len(missing_roles)} role(s) had no confirmed model -- "
            f"fallback IDs written: {', '.join(missing_roles)}"
        )
    else:
        print("\nAll roles confirmed.")


if __name__ == "__main__":
    main()
