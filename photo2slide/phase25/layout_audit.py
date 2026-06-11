"""Phase 2.5: Layout geometry audit — pre-agent quality check."""

from __future__ import annotations

from typing import Any


def audit_layout(slide_ir: dict[str, Any]) -> dict[str, Any]:
    """Audit baseline SlideIR geometry before repair agent."""
    elements = slide_ir.get("elements", [])
    sw = float(slide_ir.get("slide", {}).get("width", 13.333333))
    sh = float(slide_ir.get("slide", {}).get("height", 7.5))
    slide_area = sw * sh

    oob = 0
    tiny_text = 0
    huge_text = 0
    overlap_pairs = []
    element_count = len(elements)
    text_count = 0
    image_count = 0
    table_count = 0

    text_bboxes: list[dict] = []
    image_bboxes: list[dict] = []

    for el in elements:
        kind = el.get("kind", "")
        if kind == "text":
            text_count += 1
        elif kind == "image":
            image_count += 1
        elif kind in ("table",):
            table_count += 1

        bbox = el.get("bbox", {})
        if not bbox:
            continue
        x, y = float(bbox.get("x", 0)), float(bbox.get("y", 0))
        w, h = float(bbox.get("w", 0)), float(bbox.get("h", 0))
        area = w * h

        if x < -0.001 or y < -0.001 or x + w > sw + 0.001 or y + h > sh + 0.001:
            oob += 1
        if kind == "text":
            if area < slide_area * 0.0005:
                tiny_text += 1
            if area > slide_area * 0.3:
                huge_text += 1
            text_bboxes.append(bbox)
        elif kind == "image":
            image_bboxes.append(bbox)

    # Overlap detection: text vs image
    for i, a in enumerate(text_bboxes):
        for j, b in enumerate(image_bboxes):
            if i >= j and isinstance(b, dict):
                pass  # all pairs checked below
    for tb in text_bboxes:
        for ib in image_bboxes:
            if _bbox_overlap(tb, ib) > 0.5:
                overlap_pairs.append(
                    {"type": "text_over_image", "details": f"high_overlap_ioU"}
                )

    # Collect all x-bounds to check empty margins
    all_x = [float(el["bbox"]["x"]) for el in elements if el.get("bbox")]
    all_y = [float(el["bbox"]["y"]) for el in elements if el.get("bbox")]
    all_x2 = [float(el["bbox"]["x"]) + float(el["bbox"].get("w", 0))
              for el in elements if el.get("bbox")]
    all_y2 = [float(el["bbox"]["y"]) + float(el["bbox"].get("h", 0))
              for el in elements if el.get("bbox")]

    large_margin = False
    if all_x and all_x2:
        left_margin = min(all_x) / sw if sw else 0
        right_margin = (sw - max(all_x2)) / sw if sw else 0
        if left_margin > 0.4 or right_margin > 0.4:
            large_margin = True

    ok = (oob == 0 and len(overlap_pairs) == 0 and not large_margin)

    return {
        "element_count": element_count,
        "text_count": text_count,
        "image_count": image_count,
        "table_count": table_count,
        "out_of_bounds_count": oob,
        "tiny_text_box_count": tiny_text,
        "huge_text_box_count": huge_text,
        "overlap_risk_count": len(overlap_pairs),
        "large_empty_margin_risk": large_margin,
        "layout_audit_ok": ok,
    }


def _bbox_overlap(a: dict, b: dict) -> float:
    ax, ay = float(a["x"]), float(a["y"])
    ax2, ay2 = ax + float(a.get("w", 0)), ay + float(a.get("h", 0))
    bx, by = float(b["x"]), float(b["y"])
    bx2, by2 = bx + float(b.get("w", 0)), by + float(b.get("h", 0))
    ix, iy = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix or iy2 <= iy:
        return 0.0
    inter = (ix2 - ix) * (iy2 - iy)
    area_a = max(0.0001, (ax2 - ax) * (ay2 - ay))
    return inter / area_a
