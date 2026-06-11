"""Phase 5A v8.5: PanelIR — lightweight panel candidate representation.

Each panel candidate is a deterministic cluster of SlideIR elements
(text, image, table) whose union bbox (+ padding) defines a candidate
region for panel_border / panel_background primitives.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "panel_ir_v1"
DEFAULT_PAD_LR = 0.12   # inch, left/right padding
DEFAULT_PAD_TB = 0.10   # inch, top/bottom padding


def build_panel_ir(
    panels: list[dict[str, Any]],
    run_id: str = "vlm",
    slide_size: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Wrap a list of panel candidates into a PanelIR document."""
    if slide_size is None:
        slide_size = {"width": 13.333333, "height": 7.5, "unit": "inch"}
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "slide_size": dict(slide_size),
        "panels": panels,
    }


def compute_panel_bbox(
    element_bboxes: list[dict[str, float]],
    pad_lr: float = DEFAULT_PAD_LR,
    pad_tb: float = DEFAULT_PAD_TB,
    clamp_w: float = 13.333333,
    clamp_h: float = 7.5,
) -> dict[str, float]:
    """Compute a union bbox with padding from a list of element bboxes."""
    if not element_bboxes:
        return {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0}

    x0 = min(float(b["x"]) for b in element_bboxes)
    y0 = min(float(b["y"]) for b in element_bboxes)
    x1 = max(float(b["x"]) + float(b.get("w", 0)) for b in element_bboxes)
    y1 = max(float(b["y"]) + float(b.get("h", 0)) for b in element_bboxes)

    x = max(0.0, x0 - pad_lr)
    y = max(0.0, y0 - pad_tb)
    w = min(clamp_w - x, (x1 - x0) + 2 * pad_lr)
    h = min(clamp_h - y, (y1 - y0) + 2 * pad_tb)

    return {
        "x": round(x, 4), "y": round(y, 4),
        "w": round(max(0.0, w), 4), "h": round(max(0.0, h), 4),
    }


def dump_panel_ir(panel_ir: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(panel_ir, indent=2, ensure_ascii=False, default=str))


def load_panel_ir(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
