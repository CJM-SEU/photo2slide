"""SlideIR schema — the canonical 16:9 slide intermediate representation.

Each SlideIR represents a single slide ready for PPTX rendering.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SLIDE_ASPECT_RATIO = 16.0 / 9.0
ASPECT_TOLERANCE = 1e-3


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_slide_ir(slide_ir: dict[str, Any]) -> list[str]:
    """Return a list of validation errors.  Empty list = valid."""
    errors: list[str] = []

    slide = slide_ir.get("slide")
    if not isinstance(slide, dict):
        errors.append("'slide' must be a dict")
        return errors

    w = float(slide.get("width", 0))
    h = float(slide.get("height", 0))

    if w <= 0:
        errors.append("slide.width must be > 0")
    if h <= 0:
        errors.append("slide.height must be > 0")

    if w > 0 and h > 0:
        ar = w / h
        if abs(ar - SLIDE_ASPECT_RATIO) > ASPECT_TOLERANCE:
            errors.append(
                f"slide aspect ratio {ar:.6f} is not 16:9 "
                f"({SLIDE_ASPECT_RATIO:.6f}) within {ASPECT_TOLERANCE}"
            )

    elements = slide_ir.get("elements")
    if not isinstance(elements, list):
        errors.append("'elements' must be a list")
        return errors

    el_ids: set[str] = set()
    for el in elements:
        eid = el.get("id")
        if not eid:
            errors.append("element missing 'id'")
        elif eid in el_ids:
            errors.append(f"duplicate element id: {eid}")
        else:
            el_ids.add(eid)

        if not el.get("source_region_id"):
            errors.append(f"element {eid or '?'} missing 'source_region_id'")

        kind = el.get("kind")

        # shape elements: line uses start/end, others use bbox
        if kind == "shape":
            shape_type = el.get("shape_type")
            if not shape_type:
                errors.append(f"element {eid}: shape element requires 'shape_type'")
            if shape_type == "line":
                start = el.get("start", {})
                end_ = el.get("end", {})
                sx, sy = float(start.get("x", 0)), float(start.get("y", 0))
                ex, ey = float(end_.get("x", 0)), float(end_.get("y", 0))
                if sx < -ASPECT_TOLERANCE or sy < -ASPECT_TOLERANCE:
                    errors.append(f"element {eid}: line start out of bounds")
                if ex > w + ASPECT_TOLERANCE or ey > h + ASPECT_TOLERANCE:
                    errors.append(f"element {eid}: line end out of bounds")
            else:
                _check_bbox(errors, el, eid, w, h)
        else:
            _check_bbox(errors, el, eid, w, h)

        # kind-specific checks
        if kind == "text":
            if not el.get("text"):
                errors.append(f"element {eid}: text element requires non-empty 'text'")
        elif kind == "image":
            if not (el.get("asset_path") or el.get("asset_abs_path")):
                errors.append(f"element {eid}: image element requires 'asset_path' or 'asset_abs_path'")
        elif kind == "shape":
            pass  # already validated shape_type + bbox/start-end above
        else:
            errors.append(f"element {eid}: unknown kind {kind!r}")

    return errors


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def _check_bbox(errors: list[str], el: dict[str, Any], eid: str,
                slide_w: float, slide_h: float) -> None:
    """Validate bbox for non-line elements."""
    bbox = el.get("bbox")
    if not isinstance(bbox, dict):
        errors.append(f"element {eid}: 'bbox' must be a dict")
        return
    bx = float(bbox.get("x", 0)); by = float(bbox.get("y", 0))
    bw = float(bbox.get("w", 0)); bh = float(bbox.get("h", 0))
    if bw <= 0: errors.append(f"element {eid}: bbox.w must be > 0")
    if bh <= 0: errors.append(f"element {eid}: bbox.h must be > 0")
    if bx < -ASPECT_TOLERANCE: errors.append(f"element {eid}: bbox.x ({bx}) < 0")
    if by < -ASPECT_TOLERANCE: errors.append(f"element {eid}: bbox.y ({by}) < 0")
    if slide_w > 0 and bx + bw > slide_w + ASPECT_TOLERANCE:
        errors.append(f"element {eid}: bbox out of slide right ({bx+bw:.4f} > {slide_w})")
    if slide_h > 0 and by + bh > slide_h + ASPECT_TOLERANCE:
        errors.append(f"element {eid}: bbox out of slide bottom ({by+bh:.4f} > {slide_h})")


def dump_slide_ir(slide_ir: dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(slide_ir, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )


def load_slide_ir(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
