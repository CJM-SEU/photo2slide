"""Phase 2.5: Kimi multimodal layout critic — mock and real backends."""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _load_prompt() -> str:
    p = Path(__file__).resolve().parent.parent / "prompts" / "kimi_layout_repair_critic.md"
    if p.exists():
        return p.read_text(encoding="utf-8")
    return "You are a layout repair critic. Output JSON patch only."


def call_critic(
    target_path: str | Path,
    current_path: str | Path,
    element_summary: list[dict[str, Any]],
    backend: str = "mock",
    provider: str = "kimi",
    model: str = "kimi-k2.5",
) -> dict[str, Any]:
    if backend == "mock":
        return _mock_critic(element_summary)
    return _real_critic(target_path, current_path, element_summary, provider, model)


def _mock_critic(summary: list) -> dict[str, Any]:
    return {
        "schema_version": "layout_ir_repair_patch_v1",
        "run_id": "mock",
        "diagnosis": {
            "global_shift": False, "global_scale_issue": False,
            "group_misalignment": False,
            "major_issues": [],
            "accept_current_layout": True,
        },
        "operations": [],
        "expected_effect": {"layout_alignment_improved": False},
    }


def _real_critic(
    target_path: str | Path,
    current_path: str | Path,
    summary: list,
    provider: str,
    model: str,
) -> dict[str, Any]:
    import requests as _requests

    api_key = os.getenv("P2S_VLM_API_KEY") or os.getenv("MOONSHOT_API_KEY")
    if not api_key:
        return {"_error": "missing_api_key"}

    base_url = (os.getenv("P2S_VLM_BASE_URL", "https://api.moonshot.cn/v1")).rstrip("/")
    prompt = _load_prompt()
    ctx = json.dumps(summary[:30], indent=2)

    messages = [{"role": "user", "content": [
        {"type": "text", "text": f"{prompt}\n\nElement Summary:\n{ctx}"},
        {"type": "image_url", "image_url": {"url": _encode(target_path)}},
        {"type": "image_url", "image_url": {"url": _encode(current_path)}},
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
        parsed, report = extract_json_object_from_text(raw)
        if parsed and report.get("ok"):
            parsed["_duration_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            parsed["_raw_text"] = raw
            return parsed
        return {"_error": "parse_failed", "_raw": raw}
    except Exception as exc:
        return {"_error": str(exc)}


def _encode(path: str | Path) -> str:
    from PIL import Image
    import io
    img = Image.open(path).convert("RGB")
    w, h = img.size
    if max(w, h) > 1280:
        scale = 1280 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode('ascii')}"
