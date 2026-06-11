"""Phase 5A-1: Merge VisualPrimitiveIR entries into SlideIR as shape elements.

Out-of-bounds, invalid-bbox, and unsupported primitives are **dropped**
(not written into the output SlideIR).  The output SlideIR always passes
``validate_slide_ir``.
"""

from __future__ import annotations

import copy
from typing import Any


def _element_id(shape_type: str, index: int) -> str:
    return f"el_shape_{shape_type}_{index:04d}"


def _point_oob(x: float, y: float, sw: float, sh: float) -> bool:
    """Return True if (x, y) is outside the slide bounds."""
    return x < 0 or y < 0 or x > sw or y > sh


def _bbox_valid_and_in_bounds(
    bbox: dict[str, float], sw: float, sh: float,
) -> tuple[bool, str | None]:
    """Return ``(ok, reason)``.  *reason* is ``"invalid_bbox"``, ``"bbox_out_of_bounds"``, or None."""
    bx = float(bbox.get("x", 0)); by = float(bbox.get("y", 0))
    bw = float(bbox.get("w", 0)); bh = float(bbox.get("h", 0))
    if bw <= 0 or bh <= 0:
        return False, "invalid_bbox"
    if bx < 0 or by < 0 or bx + bw > sw or by + bh > sh:
        return False, "bbox_out_of_bounds"
    return True, None


SUPPORTED = {"rect", "roundRect", "ellipse", "line"}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def merge_visual_primitives_into_slide_ir(
    slide_ir: dict[str, Any],
    visual_primitives: dict[str, Any],
    *,
    output_schema_version: str = "slide_ir_v1",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(enriched_slide_ir, report)``.

    Invalid / unsupported / out-of-bounds primitives are silently dropped.
    The output SlideIR always passes validation (see ``validate_slide_ir``).
    """
    enriched = copy.deepcopy(slide_ir)
    elements: list[dict[str, Any]] = list(enriched.get("elements", []))
    primitives = visual_primitives.get("primitives", [])

    # v8.3: snapshot existing image elements for protection audit
    existing_images_before: dict[str, dict[str, Any]] = {}
    for el in elements:
        if el.get("kind") == "image":
            eid = el.get("id", "?")
            existing_images_before[eid] = {
                "id": eid,
                "bbox": dict(el.get("bbox", {})),
                "asset_path": el.get("asset_path"),
                "asset_abs_path": el.get("asset_abs_path"),
            }

    input_count = len(elements)
    vp_count = len(primitives)
    shape_count = 0
    invalid_count = 0
    unsupported_count = 0
    oob_count = 0
    dropped_count = 0
    shape_type_hist: dict[str, int] = {}
    warnings: list[dict[str, Any]] = []

    sw = float(enriched.get("slide", {}).get("width", 13.333333))
    sh = float(enriched.get("slide", {}).get("height", 7.5))

    for i, vp in enumerate(primitives):
        ptype = vp.get("primitive_type", "")
        pid = vp.get("id", f"vp_{i:04d}")
        drop_reason: str | None = None

        # ---- Unsupported type --------------------------------------------
        if ptype not in SUPPORTED:
            unsupported_count += 1
            dropped_count += 1
            warnings.append({
                "type": "unsupported_primitive_type",
                "primitive_id": pid, "primitive_type": ptype,
                "message": f"primitive type {ptype!r} is not supported",
            })
            continue

        style = vp.get("style", {})
        z_order = vp.get("z_order", 0)

        # ---- Build element skeleton --------------------------------------
        el: dict[str, Any] = {
            "id": _element_id(ptype, shape_count),
            "kind": "shape",
            "shape_type": ptype,
            "source_region_id": pid,
            "style": {
                "fill": style.get("fill_color"),
                "line": style.get("line_color"),
                "line_width": style.get("line_width", 1.0),
                "dash": style.get("dash", False),
                "opacity": style.get("opacity", 1.0),
            },
            "z_order": z_order,
            "metadata": {
                "source": "visual_primitive",
                "primitive_id": pid,
                "primitive_type": ptype,
                "role": vp.get("role", ""),
                "confidence": vp.get("confidence"),
            },
        }

        # ---- Geometry validation -----------------------------------------
        if ptype == "line":
            start = vp.get("start", {"x": 0, "y": 0})
            end_ = vp.get("end", {"x": 0, "y": 0})
            sx, sy = float(start["x"]), float(start["y"])
            ex, ey = float(end_["x"]), float(end_["y"])

            if _point_oob(sx, sy, sw, sh) or _point_oob(ex, ey, sw, sh):
                oob_count += 1; dropped_count += 1
                drop_reason = "bbox_out_of_bounds"
                warnings.append({
                    "type": "bbox_out_of_bounds",
                    "primitive_id": pid, "primitive_type": ptype,
                    "message": f"line {pid} has start/end outside slide bounds",
                })
            else:
                el["start"] = start; el["end"] = end_
        else:
            bbox = vp.get("bbox", {"x": 0, "y": 0, "w": 0, "h": 0})
            ok, reason = _bbox_valid_and_in_bounds(bbox, sw, sh)
            if not ok:
                if reason == "invalid_bbox":
                    invalid_count += 1
                else:
                    oob_count += 1
                dropped_count += 1
                drop_reason = reason
                warnings.append({
                    "type": reason, "primitive_id": pid,
                    "primitive_type": ptype, "bbox": bbox,
                    "message": f"{ptype} {pid} bbox invalid/oob: {bbox}",
                })
            else:
                el["bbox"] = bbox

        if drop_reason:
            continue  # ← P1: DO NOT add to SlideIR

        elements.append(el)
        shape_count += 1
        shape_type_hist[ptype] = shape_type_hist.get(ptype, 0) + 1

    # v8.4: assign default z_order to text/image elements
    for el in elements:
        if "z_order" not in el:
            kind = el.get("kind", "")
            if kind == "image":
                el["z_order"] = 50
            elif kind == "text":
                el["z_order"] = 100
            else:
                el["z_order"] = 0

    # Sort by z_order
    elements.sort(key=lambda e: e.get("z_order", 100))

    # v8.4: z_order histogram for report
    role_z_order_hist: dict[str, int] = {}
    for el in elements:
        if el.get("kind") == "shape":
            role = el.get("metadata", {}).get("role", "?")
            z = el.get("z_order", 0)
            role_z_order_hist[role] = z

    enriched["elements"] = elements
    enriched.setdefault("metadata", {})["phase5a_visual_primitives_applied"] = True

    # v8.3: verify no existing image element was modified
    image_bbox_modified = 0
    image_asset_modified = 0
    for el in elements:
        if el.get("kind") == "image":
            eid = el.get("id", "?")
            before = existing_images_before.get(eid)
            if before:
                bbox_now = el.get("bbox", {})
                bbox_before = before["bbox"]
                if (abs(float(bbox_now.get("x", 0)) - float(bbox_before.get("x", 0))) > 1e-6 or
                    abs(float(bbox_now.get("y", 0)) - float(bbox_before.get("y", 0))) > 1e-6 or
                    abs(float(bbox_now.get("w", 0)) - float(bbox_before.get("w", 0))) > 1e-6 or
                    abs(float(bbox_now.get("h", 0)) - float(bbox_before.get("h", 0))) > 1e-6):
                    image_bbox_modified += 1
                if (el.get("asset_path") != before["asset_path"] or
                    el.get("asset_abs_path") != before["asset_abs_path"]):
                    image_asset_modified += 1

    report: dict[str, Any] = {
        "ok": (invalid_count == 0 and dropped_count == 0
               and image_bbox_modified == 0 and image_asset_modified == 0),
        "schema_version": output_schema_version,
        "input_element_count": input_count,
        "visual_primitive_count": vp_count,
        "shape_element_count": shape_count,
        "output_element_count": len(elements),
        "renderable_primitive_count": shape_count,
        "dropped_primitive_count": dropped_count,
        "invalid_primitive_count": invalid_count,
        "unsupported_primitive_count": unsupported_count,
        "bbox_out_of_bounds_count": oob_count,
        "existing_image_bbox_modified_count": image_bbox_modified,
        "existing_image_asset_modified_count": image_asset_modified,
        "z_order_normalized": True,
        "role_z_order_histogram": role_z_order_hist,
        "shape_type_histogram": shape_type_hist,
        "warnings": warnings,
    }

    return enriched, report
