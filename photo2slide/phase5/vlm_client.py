"""Phase 5A-2V: VLM client interface (mock + Kimi real backend).

Configuration (environment variables):
    P2S_VLM_PROVIDER       — provider name (default: "kimi")
    P2S_VLM_BASE_URL       — API base URL (default: https://api.moonshot.cn/v1)
    P2S_VLM_API_KEY        — API key (takes precedence over MOONSHOT_API_KEY)
    MOONSHOT_API_KEY       — API key (fallback)
    P2S_VLM_MODEL          — model name (default: kimi-k2.5)
    P2S_VLM_TEMPERATURE    — temperature (default: 0.0 for deterministic output)

Kimi official docs: https://platform.kimi.com/docs/llms.txt
Base URL aligns with https://api.moonshot.cn/v1 (not .ai).
API key is NEVER written to logs, reports, or artifacts.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_MOCK_PRIMITIVES: list[dict[str, Any]] = [
    {"id": "vp_mock_marker_1", "primitive_type": "ellipse", "role": "number_marker",
     "bbox_px": [70, 150, 105, 185],
     "style": {"fill_color": "#F2C94C", "line_color": "#F2C94C", "line_width": 1.0, "dash": False, "opacity": 1.0},
     "z_order": 10, "confidence": 0.90, "reason": "yellow circular marker 1"},
    {"id": "vp_mock_marker_2", "primitive_type": "ellipse", "role": "number_marker",
     "bbox_px": [70, 195, 105, 230],
     "style": {"fill_color": "#F2C94C", "line_color": "#F2C94C", "line_width": 1.0, "dash": False, "opacity": 1.0},
     "z_order": 10, "confidence": 0.88, "reason": "yellow circular marker 2"},
    {"id": "vp_mock_marker_3", "primitive_type": "ellipse", "role": "number_marker",
     "bbox_px": [70, 240, 105, 275],
     "style": {"fill_color": "#F2C94C", "line_color": "#F2C94C", "line_width": 1.0, "dash": False, "opacity": 1.0},
     "z_order": 10, "confidence": 0.85, "reason": "yellow circular marker 3"},
    {"id": "vp_mock_marker_4", "primitive_type": "ellipse", "role": "number_marker",
     "bbox_px": [70, 285, 105, 320],
     "style": {"fill_color": "#F2C94C", "line_color": "#F2C94C", "line_width": 1.0, "dash": False, "opacity": 1.0},
     "z_order": 10, "confidence": 0.82, "reason": "yellow circular marker 4"},
    {"id": "vp_mock_vertical_rule", "primitive_type": "line", "role": "vertical_rule",
     "start_px": [90, 145], "end_px": [90, 390],
     "style": {"line_color": "#D9A300", "line_width": 2.0, "dash": False, "opacity": 1.0},
     "z_order": 5, "confidence": 0.88, "reason": "vertical line"},
    {"id": "vp_mock_panel_border", "primitive_type": "rect", "role": "panel_border",
     "bbox_px": [60, 110, 600, 430],
     "style": {"fill_color": None, "line_color": "#D9A300", "line_width": 1.5, "dash": False, "opacity": 1.0},
     "z_order": 1, "confidence": 0.78, "reason": "panel border"},
    {"id": "vp_mock_background", "primitive_type": "rect", "role": "background_block",
     "bbox_px": [62, 112, 598, 428],
     "style": {"fill_color": "#FFF8E1", "line_color": None, "line_width": 0, "dash": False, "opacity": 1.0},
     "z_order": 0, "confidence": 0.72, "reason": "background fill"},
]

DEFAULT_PROVIDER = "kimi"
DEFAULT_BASE_URL = "https://api.moonshot.cn/v1"
DEFAULT_MODEL = "kimi-k2.5"
DEFAULT_TEMPERATURE = 0.0


def _resolve_api_key() -> str | None:
    """API key priority: P2S_VLM_API_KEY > MOONSHOT_API_KEY."""
    return os.getenv("P2S_VLM_API_KEY") or os.getenv("MOONSHOT_API_KEY")


def _encode_image_to_data_url(image_path: Path) -> str:
    image_path = Path(image_path)
    suffix = image_path.suffix.lower().lstrip(".")
    mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp"}.get(suffix, "png")
    data = image_path.read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:image/{mime};base64,{b64}"


# ---------------------------------------------------------------------------
# Real API call
# ---------------------------------------------------------------------------

def call_kimi_vision(
    image_path: str | Path,
    prompt: str,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = 120.0,
    temperature: float | None = None,
) -> dict[str, Any]:
    import requests as _requests

    base_url = (base_url or os.getenv("P2S_VLM_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
    api_key = api_key or _resolve_api_key()
    model = model or os.getenv("P2S_VLM_MODEL", DEFAULT_MODEL)
    # Only use explicitly set temperature or explicitly set env var.
    # Do NOT inject a default temperature=0.0 — some models (Kimi k2.5)
    # reject it. Omit `temperature` from the body when not configured.
    if temperature is None:
        env_temp = os.getenv("P2S_VLM_TEMPERATURE")
        if env_temp is not None:
            temperature = float(env_temp)
        # else: keep None → omit from body

    if not api_key:
        return {"ok": False, "raw_text": "", "raw_response": {},
                "error": "P2S_VLM_API_KEY (or MOONSHOT_API_KEY) is not set",
                "error_type": "missing_api_key", "duration_ms": 0}

    data_url = _encode_image_to_data_url(Path(image_path))

    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": data_url}},
    ]}]

    body: dict[str, Any] = {
        "model": model, "messages": messages,
        "max_tokens": 4096,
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
            "model": model, "provider": os.getenv("P2S_VLM_PROVIDER", DEFAULT_PROVIDER),
        }

        if resp.status_code != 200:
            safe_resp["response_body"] = resp.text[:1000]
            return {"ok": False, "raw_text": "", "raw_response": safe_resp,
                    "error": f"API returned HTTP {resp.status_code}: {resp.text[:500]}",
                    "error_type": f"http_{resp.status_code}", "duration_ms": round(duration_ms, 2)}

        data = resp.json()
        safe_resp["usage"] = data.get("usage", {})
        safe_resp["model"] = data.get("model", model)
        safe_resp["id"] = data.get("id", "")

        choices = data.get("choices", [])
        if not choices:
            return {"ok": False, "raw_text": "", "raw_response": safe_resp,
                    "error": "API returned no choices", "error_type": "empty_choices",
                    "duration_ms": round(duration_ms, 2)}

        message = choices[0].get("message", {})
        raw_text = message.get("content", "") or message.get("reasoning_content", "")

        safe_msg = {k: v for k, v in message.items() if k not in ("content", "reasoning_content")}
        safe_msg["content_length"] = len(message.get("content", ""))
        safe_msg["reasoning_length"] = len(message.get("reasoning_content", ""))
        safe_resp["message_summary"] = safe_msg

        return {"ok": True, "raw_text": raw_text, "raw_response": safe_resp,
                "error": None, "error_type": None, "duration_ms": round(duration_ms, 2)}
    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        return {"ok": False, "raw_text": "", "raw_response": {},
                "error": str(exc), "error_type": type(exc).__name__,
                "duration_ms": round(duration_ms, 2)}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def propose_via_backend(
    image_path: str | Path,
    *,
    backend: str = "mock",
    prompt: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if backend == "mock":
        logger.info("[vlm-client] backend=mock → returning %d mock primitives", len(_MOCK_PRIMITIVES))
        return {
            "schema_version": "vlm_visual_primitive_proposal_v1",
            "image_size": {"width": 1280, "height": 720},
            "primitives": list(_MOCK_PRIMITIVES),
        }

    if backend == "vlm":
        return _call_and_parse(image_path, prompt=prompt, config=config or {})

    raise ValueError(f"Unknown backend: {backend!r}. Use 'mock' or 'vlm'.")


def _call_and_parse(
    image_path: str | Path,
    *,
    prompt: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = config or {}
    base_url = cfg.get("base_url")
    api_key = cfg.get("api_key") or _resolve_api_key()
    model = cfg.get("model")
    timeout = float(cfg.get("timeout", 120))
    temperature = cfg.get("temperature")
    max_retries = int(cfg.get("max_retries", 1))

    if prompt is None:
        prompt = _load_default_prompt()

    for attempt in range(max_retries + 1):
        result = call_kimi_vision(
            image_path, prompt, base_url=base_url,
            api_key=api_key, model=model, timeout=timeout,
            temperature=temperature,
        )

        if not result["ok"]:
            return {
                "schema_version": "vlm_visual_primitive_proposal_v1",
                "image_size": {"width": 1280, "height": 720},
                "primitives": [],
                "_vlm_error": True, "_vlm_error_result": result,
            }

        raw_text = result["raw_text"]
        from photo2slide.phase5.vlm_json_parser import extract_json_object_from_text
        parsed, parse_report = extract_json_object_from_text(raw_text)

        if parsed is not None and parse_report.get("ok"):
            parsed["_vlm_response"] = result.get("raw_response", {})
            parsed["_vlm_duration_ms"] = result.get("duration_ms")
            parsed["_vlm_raw_text"] = raw_text
            return parsed

        if attempt < max_retries:
            prompt = _repair_prompt(prompt)
            logger.info("[vlm-client] parse failed (attempt %d → retrying)", attempt + 1)
            continue

        return {
            "schema_version": "vlm_visual_primitive_proposal_v1",
            "image_size": {"width": 1280, "height": 720}, "primitives": [],
            "_vlm_error": True, "_vlm_error_result": result,
            "_parse_error": True, "_parse_report": parse_report,
        }


def _load_default_prompt() -> str:
    # Prefer new prompt file; fall back to legacy
    prompt_path = Path(__file__).resolve().parent.parent / "prompts" / "kimi_visual_primitives.md"
    if not prompt_path.exists():
        prompt_path = Path(__file__).resolve().parent.parent / "prompts" / "kimi_visual_primitive_proposal.md"
    if prompt_path.exists():
        return prompt_path.read_text(encoding="utf-8")
    return "Extract visual primitives from this slide image. Return JSON only."


def _repair_prompt(original: str) -> str:
    return ("Your previous output was not valid JSON. Return JSON only. "
            "No markdown. No explanation. Use the required schema exactly.\n\n" + original)
