"""VisualPrimitiveIR schema (Phase 5A-1) — low-level visual structure primitives.

Each primitive represents a detected visual element (panel border, background
block, divider line, number marker, etc.) expressed in slide-inch coordinates.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "visual_primitive_ir_v1"
SUPPORTED_PRIMITIVE_TYPES = {"rect", "roundRect", "ellipse", "line"}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_visual_primitives(vp: dict[str, Any]) -> list[str]:
    """Return a list of validation errors.  Empty list = valid."""
    errors: list[str] = []

    if vp.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION!r}")

    slide_size = vp.get("slide_size")
    if not isinstance(slide_size, dict):
        errors.append("slide_size is required")
    else:
        sw = float(slide_size.get("width", 0))
        sh = float(slide_size.get("height", 0))
        if sw <= 0:
            errors.append("slide_size.width must be > 0")
        if sh <= 0:
            errors.append("slide_size.height must be > 0")

    primitives = vp.get("primitives")
    if not isinstance(primitives, list):
        errors.append("primitives must be a list")
        return errors

    for p in primitives:
        pid = p.get("id", "?")
        ptype = p.get("primitive_type", "")

        if ptype not in SUPPORTED_PRIMITIVE_TYPES:
            errors.append(f"primitive {pid}: unsupported primitive_type {ptype!r}")
            continue

        # Line uses start/end; others use bbox
        if ptype == "line":
            start = p.get("start", {})
            end_ = p.get("end", {})
            sx, sy = float(start.get("x", 0)), float(start.get("y", 0))
            ex, ey = float(end_.get("x", 0)), float(end_.get("y", 0))
            if sx < 0 or sy < 0 or ex < 0 or ey < 0:
                errors.append(f"primitive {pid}: line start/end out of bounds")
        else:
            bbox = p.get("bbox", {})
            bx, by, bw, bh = (
                float(bbox.get("x", 0)), float(bbox.get("y", 0)),
                float(bbox.get("w", 0)), float(bbox.get("h", 0)),
            )
            if bw <= 0:
                errors.append(f"primitive {pid}: bbox.w must be > 0")
            if bh <= 0:
                errors.append(f"primitive {pid}: bbox.h must be > 0")

    return errors


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def dump_visual_primitives(vp: dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(vp, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )


def load_visual_primitives(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
