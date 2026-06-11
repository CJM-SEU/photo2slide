"""Phase 6: Kimi multimodal layout critic — mock and real backends."""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CRITIC_PROMPT = None


def _load_critic_prompt() -> str:
    global _CRITIC_PROMPT
    if _CRITIC_PROMPT:
        return _CRITIC_PROMPT
    prompt_path = Path(__file__).resolve().parent.parent / "prompts" / "kimi_ir_repair_critic.md"
    if prompt_path.exists():
        _CRITIC_PROMPT = prompt_path.read_text(encoding="utf-8")
    else:
        _CRITIC_PROMPT = "You are a layout repair critic. Output JSON patch only."
    return _CRITIC_PROMPT


def call_critic(
    target_image_path: str | Path,
    current_image_path: str | Path,
    context: dict[str, Any],
    backend: str = "mock",
    provider: str = "kimi",
    model: str = "kimi-k2.5",
) -> dict[str, Any]:
    """Call Kimi (or mock) as layout critic.

    Returns a parsed patch dict.
    """
    if backend == "mock":
        return _mock_critic(context)

    return _real_critic(target_image_path, current_image_path, context, provider, model)


def _mock_critic(context: dict[str, Any]) -> dict[str, Any]:
    """Mock critic: detect overboxing and propose drops."""
    from photo2slide.phase6.ir_patch_schema import build_empty_patch

    overboxing = (context.get("overboxing_report") or {}).get("overboxing_audit", {})
    risk = overboxing.get("overboxing_risk", False)
    panels = (context.get("panel_candidates") or {}).get("panels", [])

    if not risk or not panels:
        patch = build_empty_patch(context.get("run_id", "mock"))
        patch["diagnosis"]["reason"] = "No overboxing detected — accept current."
        return patch

    # Drop the lowest-scored panel_border shapes
    patch = build_empty_patch(context.get("run_id", "mock"))
    patch["diagnosis"] = {
        "overboxing": True, "missing_border": False,
        "misaligned_border": False,
        "reason": "Too many panel borders detected around single text lines.",
    }

    # Simulate dropping the lowest-score panels
    sorted_panels = sorted(panels, key=lambda p: p.get("candidate_score", 0))
    for p in sorted_panels[:3]:
        if p.get("candidate_score", 0) < 0.5:
            patch["operations"].append({
                "op": "drop_shape",
                "target_id": f"el_shape_rect_{(sorted_panels.index(p)+1):04d}",
                "target_role": "panel_border",
                "reason": "Low-score single-text panel border — overboxing.",
            })

    patch["expected_effect"] = {
        "panel_border_count_after": max(0, overboxing.get("panel_border_count", 0) - len(patch["operations"])),
        "overboxing_reduced": True,
    }
    return patch


def _real_critic(
    target_path: str | Path,
    current_path: str | Path,
    context: dict[str, Any],
    provider: str,
    model: str,
) -> dict[str, Any]:
    import requests as _requests

    from photo2slide.phase0.slide_boundary_vlm import _resolve_api_key

    api_key = os.getenv("P2S_VLM_API_KEY") or os.getenv("MOONSHOT_API_KEY")
    if not api_key:
        return {"_error": "missing_api_key"}

    base_url = (os.getenv("P2S_VLM_BASE_URL", "https://api.moonshot.cn/v1")).rstrip("/")
    prompt = _load_critic_prompt()
    context_json = json.dumps({
        "overboxing": context.get("overboxing_report"),
        "panel_candidates_count": len((context.get("panel_candidates") or {}).get("panels", [])),
    }, indent=2)

    full_prompt = f"{prompt}\n\nContext:\n{context_json}"

    # Build multimodal message
    messages = [{"role": "user", "content": [
        {"type": "text", "text": full_prompt},
        {"type": "image_url", "image_url": {"url": _encode_image(target_path)}},
        {"type": "image_url", "image_url": {"url": _encode_image(current_path)}},
    ]}]

    t0 = time.perf_counter()
    try:
        resp = _requests.post(
            f"{base_url}/chat/completions",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            json={"model": model, "messages": messages, "max_tokens": 2048,
                  "thinking": {"type": "disabled"}},
            timeout=120,
        )
        if resp.status_code != 200:
            return {"_error": f"http_{resp.status_code}", "_body": resp.text[:500]}

        data = resp.json()
        choices = data.get("choices", [])
        if not choices:
            return {"_error": "empty_choices"}

        raw = choices[0].get("message", {}).get("content", "")
        from photo2slide.phase5.vlm_json_parser import extract_json_object_from_text
        parsed, parse_report = extract_json_object_from_text(raw)
        if parsed and parse_report.get("ok"):
            parsed["_duration_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            parsed["_raw_text"] = raw
            return parsed
        return {"_error": "parse_failed", "_raw": raw}

    except Exception as exc:
        return {"_error": str(exc)}


def _encode_image(path: str | Path) -> str:
    from PIL import Image
    import io
    img = Image.open(path).convert("RGB")
    w, h = img.size
    if max(w, h) > 1280:
        scale = 1280 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"
