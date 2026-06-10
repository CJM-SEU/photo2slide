"""Phase 5A-2V: VLM raw proposal → standard VisualPrimitiveIR validator.

Dynamic coordinate conversion — uses ``image_size`` from the raw proposal
(not hardcoded 1280×720) and ``slide_ir.slide`` for slide dimensions.
"""

from __future__ import annotations

import logging
from typing import Any

from photo2slide.render.pptx_renderer import normalize_hex_color

logger = logging.getLogger(__name__)

VISUAL_PRIMITIVE_SCHEMA = "visual_primitive_ir_v1"
RAW_SCHEMA = "vlm_visual_primitive_proposal_v1"
# Also accepted as raw (VLM may output the target schema directly)
ACCEPTED_RAW_SCHEMAS = {RAW_SCHEMA, "visual_primitive_ir_v1"}

SUPPORTED_TYPES = {"rect", "roundRect", "ellipse", "line"}

ROLE_WHITELIST = {
    "page_header_bg", "section_header_bg",
    "panel_background", "panel_border",
    "divider", "vertical_rule",
    "number_marker", "bullet_marker",
    "decorative_block",
    "background_block",       # legacy alias
}

SEMANTIC_REDRAW_ROLES = {
    "diagram_arrow", "logic_block", "flow_node", "legend_block",
    "table_grid_candidate", "chart_bar", "chart_line",
    "image_internal_block", "unknown_visual",
}


def _px_to_inch_bbox(bbox_px: list[float], *, img_w: float, img_h: float,
                     slide_w: float, slide_h: float) -> dict[str, float]:
    x0, y0, x1, y1 = [float(v) for v in bbox_px]
    return {
        "x": max(0.0, round(x0 / img_w * slide_w, 4)),
        "y": max(0.0, round(y0 / img_h * slide_h, 4)),
        "w": max(0.0, round((x1 - x0) / img_w * slide_w, 4)),
        "h": max(0.0, round((y1 - y0) / img_h * slide_h, 4)),
    }


def _px_to_inch_point(x: float, y: float, *, img_w: float, img_h: float,
                      slide_w: float, slide_h: float) -> dict[str, float]:
    return {
        "x": round(x / img_w * slide_w, 4),
        "y": round(y / img_h * slide_h, 4),
    }


def _validate_style(style: dict[str, Any]) -> tuple[dict[str, Any], int]:
    warnings = 0
    ns: dict[str, Any] = {
        "fill_color": normalize_hex_color(style.get("fill_color")),
        "line_color": normalize_hex_color(style.get("line_color")),
        "line_width": float(style.get("line_width", 1.0)),
        "dash": bool(style.get("dash", False)),
        "opacity": float(style.get("opacity", 1.0)),
    }
    if style.get("fill_color") and ns["fill_color"] is None:
        ns["fill_color"] = None; warnings += 1
    if style.get("line_color") and ns["line_color"] is None:
        ns["line_color"] = "#666666"; warnings += 1
    return ns, warnings


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def validate_and_convert_vlm_proposal_to_visual_ir(
    raw_proposal: dict[str, Any],
    *,
    slide_ir: dict[str, Any] | None = None,
    min_confidence: float = 0.5,
) -> tuple[dict[str, Any], dict[str, Any]]:
    slide = (slide_ir or {}).get("slide", {})
    slide_w = float(slide.get("width", 13.333333))
    slide_h = float(slide.get("height", 7.5))

    report: dict[str, Any] = {
        "ok": True, "backend": "validator",
        "raw_primitive_count": 0, "kept_primitive_count": 0,
        "dropped_primitive_count": 0, "low_confidence_drop_count": 0,
        "unsupported_primitive_count": 0, "bbox_out_of_bounds_count": 0,
        "role_normalized_count": 0, "semantic_redraw_blocked_count": 0,
        "forbidden_region_drop_count": 0, "style_warning_count": 0,
        "shape_type_histogram": {}, "role_histogram": {}, "warnings": [],
    }

    raw_schema = raw_proposal.get("schema_version", "")
    if raw_schema not in ACCEPTED_RAW_SCHEMAS:
        report["ok"] = False
        report["error"] = f"unsupported raw schema: {raw_schema!r}"
        return _empty_ir(), report

    img_size = raw_proposal.get("image_size", {})
    img_w = float(img_size.get("width", 0))
    img_h = float(img_size.get("height", 0))
    if img_w <= 0 or img_h <= 0:
        report["ok"] = False
        report["error"] = "invalid image_size in raw proposal"
        report["warnings"].append({"type": "invalid_image_size"})
        return _empty_ir(), report

    raw_prims = raw_proposal.get("primitives", [])
    report["raw_primitive_count"] = len(raw_prims)

    kept: list[dict[str, Any]] = []
    for i, rp in enumerate(raw_prims):
        pid = rp.get("id", f"vp_raw_{i:04d}")
        ptype = rp.get("primitive_type") or rp.get("type", "")  # tolerate "type" alias
        drop: str | None = None

        # -- type whitelist --
        if ptype not in SUPPORTED_TYPES:
            report["unsupported_primitive_count"] += 1
            report["dropped_primitive_count"] += 1
            report["warnings"].append({"type": "unsupported_primitive_type", "primitive_id": pid, "primitive_type": ptype})
            continue

        # -- confidence --
        conf = float(rp.get("confidence", 0.5))
        if conf < min_confidence:
            report["low_confidence_drop_count"] += 1
            report["dropped_primitive_count"] += 1
            continue

        # -- role --
        role = rp.get("role", "unknown_visual")

        # Semantic redraw gate: block roles that indicate diagram/chart/table
        # internal reconstruction
        if role in SEMANTIC_REDRAW_ROLES:
            report["semantic_redraw_blocked_count"] += 1
            report["dropped_primitive_count"] += 1
            report["warnings"].append({"type": "semantic_redraw_blocked", "primitive_id": pid, "role": role})
            continue

        if role not in ROLE_WHITELIST:
            role = "decorative_block"
            report["role_normalized_count"] += 1

        # -- style --
        style, sw = _validate_style(rp.get("style", {}))
        report["style_warning_count"] += sw

        z_order = int(rp.get("z_order", 0))
        if role in ("background_block", "section_header_bg"):
            z_order = 0
        elif ptype == "line":
            z_order = max(z_order, 5)
        elif role == "number_marker":
            z_order = 10

        # -- geometry (DYNAMIC conversion — Fix 4) --
        if ptype == "line":
            sp = rp.get("start_px") or rp.get("start", [])
            ep = rp.get("end_px") or rp.get("end", [])
            if len(sp) != 2 or len(ep) != 2:
                drop = "invalid_line_coords"
            else:
                sx, sy = float(sp[0]), float(sp[1])
                ex, ey = float(ep[0]), float(ep[1])
                if sx < 0 or sy < 0 or sx > img_w or sy > img_h or ex < 0 or ey < 0 or ex > img_w or ey > img_h:
                    drop = "bbox_out_of_bounds"
                else:
                    start_inch = _px_to_inch_point(sx, sy, img_w=img_w, img_h=img_h, slide_w=slide_w, slide_h=slide_h)
                    end_inch = _px_to_inch_point(ex, ey, img_w=img_w, img_h=img_h, slide_w=slide_w, slide_h=slide_h)
        else:
            bpx = rp.get("bbox_px") or rp.get("bbox", [])
            if len(bpx) != 4:
                drop = "invalid_bbox"
            else:
                x0, y0, x1, y1 = [float(v) for v in bpx]
                if x0 < 0 or y0 < 0 or x1 > img_w or y1 > img_h or x0 >= x1 or y0 >= y1:
                    drop = "bbox_out_of_bounds"
                else:
                    bbox_inch = _px_to_inch_bbox(bpx, img_w=img_w, img_h=img_h, slide_w=slide_w, slide_h=slide_h)
                    if (bbox_inch["x"] < 0 or bbox_inch["y"] < 0 or
                        bbox_inch["x"] + bbox_inch["w"] > slide_w + 0.01 or
                        bbox_inch["y"] + bbox_inch["h"] > slide_h + 0.01):
                        drop = "bbox_out_of_bounds"

        if drop:
            if drop == "bbox_out_of_bounds":
                report["bbox_out_of_bounds_count"] += 1
            report["dropped_primitive_count"] += 1
            report["warnings"].append({"type": drop, "primitive_id": pid, "primitive_type": ptype})
            continue

        vp: dict[str, Any] = {
            "primitive_type": ptype, "role": role, "style": style,
            "z_order": z_order, "confidence": round(conf, 2),
            "source": "vlm_visual_primitive_proposal",
            "metadata": {"reason": rp.get("reason", ""), "vlm_id": pid},
        }
        if ptype == "line":
            vp["start"] = start_inch; vp["end"] = end_inch
            vp["metadata"]["start_px"] = sp; vp["metadata"]["end_px"] = ep
        else:
            vp["bbox"] = bbox_inch; vp["metadata"]["bbox_px"] = bpx

        kept.append(vp)

    for i, p in enumerate(kept):
        p["id"] = f"vp_{i+1:04d}"

    for p in kept:
        pt = p["primitive_type"]; report["shape_type_histogram"][pt] = report["shape_type_histogram"].get(pt, 0) + 1
        pr = p.get("role", "?"); report["role_histogram"][pr] = report["role_histogram"].get(pr, 0) + 1

    report["kept_primitive_count"] = len(kept)

    # Fix 3: report.ok = all drops zero
    report["ok"] = (
        report.get("dropped_primitive_count", 0) == 0 and
        report.get("unsupported_primitive_count", 0) == 0 and
        report.get("bbox_out_of_bounds_count", 0) == 0 and
        report.get("low_confidence_drop_count", 0) == 0
    )

    vp_ir: dict[str, Any] = {
        "schema_version": VISUAL_PRIMITIVE_SCHEMA,
        "run_id": raw_proposal.get("run_id", "vlm"),
        "coord_space": "slide",
        "slide_size": {"width": slide_w, "height": slide_h, "unit": "inch"},
        "primitives": kept,
    }

    return vp_ir, report


def _empty_ir() -> dict[str, Any]:
    return {
        "schema_version": VISUAL_PRIMITIVE_SCHEMA, "run_id": "vlm_empty",
        "coord_space": "slide",
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "primitives": [],
    }
