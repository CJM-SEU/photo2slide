"""Phase 0 Preprocess: VLM-assisted slide boundary detection.

Calls a multimodal model (Kimi) to identify the four outer corners of a
projected presentation slide in a photo.  Returns per-corner pixel coordinates.

API key priority: ``P2S_VLM_API_KEY`` > ``MOONSHOT_API_KEY``.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER = "kimi"
DEFAULT_BASE_URL = "https://api.moonshot.cn/v1"
DEFAULT_MODEL = "kimi-k2.5"
DEFAULT_MAX_TOKENS = 1024
HARD_MAX_TOKENS = 2048
MAX_IMAGE_SIDE = 1280
JPEG_QUALITY = 85
SCHEMA_VERSION = "slide_boundary_proposal_v1"


def _resolve_api_key() -> str | None:
    return os.getenv("P2S_VLM_API_KEY") or os.getenv("MOONSHOT_API_KEY")


def _load_prompt() -> str:
    prompt_path = Path(__file__).resolve().parent.parent / "prompts" / "kimi_slide_boundary.md"
    if prompt_path.exists():
        return prompt_path.read_text(encoding="utf-8")
    logger.warning("slide boundary prompt file not found, using fallback")
    return (
        "Identify the outer boundary of the projected slide in this photo. "
        "Return JSON with corners_px: top_left, top_right, bottom_right, bottom_left."
    )


def _compress_image(image_path: Path) -> tuple[bytes, int, int]:
    """Compress image to max_side ≤ 1280 and JPEG quality 85.

    Returns ``(jpeg_bytes, width, height)`` of the compressed image.
    """
    img = Image.open(image_path).convert("RGB")
    w, h = img.size
    max_side = max(w, h)
    if max_side > MAX_IMAGE_SIDE:
        scale = MAX_IMAGE_SIDE / max_side
        new_w = max(1, int(w * scale))
        new_h = max(1, int(h * scale))
        img = img.resize((new_w, new_h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=JPEG_QUALITY)
    return buf.getvalue(), img.size[0], img.size[1]


def _encode_jpeg_bytes_to_data_url(jpeg_bytes: bytes) -> str:
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def detect_slide_boundary_vlm(
    image_path: str | Path,
    *,
    provider: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = 120.0,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float | None = None,
) -> dict[str, Any]:
    """Detect the slide boundary four corners via VLM.

    Returns::

        {
            "ok": True,
            "raw_text": "...",
            "raw_response": {...},        # sanitised API response
            "parsed": {                   # parsed boundary proposal
                "schema_version": "slide_boundary_proposal_v1",
                "image_size": {"width": 1024, "height": 768},
                "corners_px": { ... },
                "confidence": 0.88,
                "reason": "..."
            },
            "parse_ok": True,
            "duration_ms": 1234.5,
            "compressed_size": [1024, 768],
        }
    """
    import requests as _requests

    image_path = Path(image_path)
    provider = provider or os.getenv("P2S_VLM_PROVIDER", DEFAULT_PROVIDER)
    base_url = (base_url or os.getenv("P2S_VLM_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
    api_key = api_key or _resolve_api_key()
    model = model or os.getenv("P2S_VLM_MODEL", DEFAULT_MODEL)
    max_tokens = min(max_tokens, HARD_MAX_TOKENS)

    if not api_key:
        return {
            "ok": False, "error": "P2S_VLM_API_KEY (or MOONSHOT_API_KEY) is not set",
            "error_type": "missing_api_key", "raw_text": "", "raw_response": {},
            "parsed": None, "parse_ok": False, "duration_ms": 0,
            "compressed_size": None,
        }

    # Compress image
    jpeg_bytes, comp_w, comp_h = _compress_image(image_path)
    data_url = _encode_jpeg_bytes_to_data_url(jpeg_bytes)

    prompt = _load_prompt()

    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": data_url}},
    ]}]

    body: dict[str, Any] = {
        "model": model, "messages": messages,
        "max_tokens": max_tokens,
        "thinking": {"type": "disabled"},
    }
    if temperature is not None:
        body["temperature"] = temperature

    t0 = time.perf_counter()
    try:
        resp = _requests.post(
            f"{base_url}/chat/completions",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            json=body, timeout=timeout,
        )
        duration_ms = (time.perf_counter() - t0) * 1000.0

        safe_resp = {
            "status_code": resp.status_code,
            "headers": {k: v for k, v in resp.headers.items()
                        if k.lower() not in ("authorization", "set-cookie")},
            "model": model, "provider": provider,
        }

        if resp.status_code != 200:
            safe_resp["response_body"] = resp.text[:1000]
            return {
                "ok": False, "error": f"API returned HTTP {resp.status_code}: {resp.text[:500]}",
                "error_type": f"http_{resp.status_code}", "raw_text": "",
                "raw_response": safe_resp, "parsed": None, "parse_ok": False,
                "duration_ms": round(duration_ms, 2), "compressed_size": [comp_w, comp_h],
            }

        data = resp.json()
        safe_resp["usage"] = data.get("usage", {})
        safe_resp["model"] = data.get("model", model)
        safe_resp["id"] = data.get("id", "")

        choices = data.get("choices", [])
        if not choices:
            return {
                "ok": False, "error": "API returned no choices",
                "error_type": "empty_choices", "raw_text": "",
                "raw_response": safe_resp, "parsed": None, "parse_ok": False,
                "duration_ms": round(duration_ms, 2), "compressed_size": [comp_w, comp_h],
            }

        message = choices[0].get("message", {})
        raw_text = message.get("content", "") or message.get("reasoning_content", "")

        safe_msg = {k: v for k, v in message.items() if k not in ("content", "reasoning_content")}
        safe_msg["content_length"] = len(message.get("content", ""))
        safe_msg["reasoning_length"] = len(message.get("reasoning_content", ""))
        safe_resp["message_summary"] = safe_msg

        # Parse JSON from raw_text
        from photo2slide.phase5.vlm_json_parser import extract_json_object_from_text
        parsed, parse_report = extract_json_object_from_text(raw_text)
        parse_ok = parse_report.get("ok", False)

        return {
            "ok": True, "raw_text": raw_text, "raw_response": safe_resp,
            "parsed": parsed, "parse_ok": parse_ok,
            "parse_report": parse_report,
            "duration_ms": round(duration_ms, 2),
            "compressed_size": [comp_w, comp_h],
            "error": None, "error_type": None,
        }

    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False, "error": str(exc), "error_type": type(exc).__name__,
            "raw_text": "", "raw_response": {}, "parsed": None, "parse_ok": False,
            "duration_ms": round(duration_ms, 2), "compressed_size": [comp_w, comp_h],
        }
