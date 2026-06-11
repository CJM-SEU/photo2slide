"""Phase 5A v8.5: Panel-to-element alignment audit.

Checks whether panel_border / panel_background shapes correctly
enclose their corresponding text/image/table elements, quantifies
misalignment, and writes diagnostic reports.
"""

from __future__ import annotations

from typing import Any


def audit_panel_alignment(
    enhanced_slide_ir: dict[str, Any],
    panel_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit panel-to-element alignment.

    For each shape element with role in ('panel_border', 'panel_background'),
    check which text/image elements are inside the panel bbox.

    Returns a dict with per-panel details and global summary.
    """
    elements = enhanced_slide_ir.get("elements", [])

    # Build element lookup
    text_elements: list[dict[str, Any]] = []
    image_elements: list[dict[str, Any]] = []
    shape_elements: list[dict[str, Any]] = []
    for el in elements:
        kind = el.get("kind", "")
        if kind == "text":
            text_elements.append(el)
        elif kind == "image":
            image_elements.append(el)
        elif kind == "shape":
            role = el.get("metadata", {}).get("role", "")
            if role in ("panel_border", "panel_background"):
                shape_elements.append(el)

    panel_details: list[dict[str, Any]] = []
    total_misaligned = 0
    total_text_outside = 0
    total_image_outside = 0

    for shape in shape_elements:
        sb = shape.get("bbox", {})
        if not sb:
            continue

        sx, sy = float(sb.get("x", 0)), float(sb.get("y", 0))
        sw, sh = float(sb.get("w", 0)), float(sb.get("h", 0))
        sx2, sy2 = sx + sw, sy + sh

        # Count text elements
        contained_text = 0
        outside_text = []
        text_bboxes = []
        for t in text_elements:
            tb = t.get("bbox", {})
            if not tb:
                continue
            tx, ty = float(tb.get("x", 0)), float(tb.get("y", 0))
            tw, th = float(tb.get("w", 0)), float(tb.get("h", 0))
            tx2, ty2 = tx + tw, ty + th
            # Does text partially overlap the panel?
            overlaps = (tx2 > sx and tx < sx2 and ty2 > sy and ty < sy2)
            fully_inside = (tx >= sx and ty >= sy and tx2 <= sx2 and ty2 <= sy2)
            if fully_inside:
                contained_text += 1
                text_bboxes.append(tb)
            elif overlaps:
                # Text straddles panel boundary → misalignment
                outside_text.append(t["id"])
            # Note: text completely outside is irrelevant to this panel

        # Count image elements inside
        contained_image = 0
        for img in image_elements:
            ib = img.get("bbox", {})
            if not ib:
                continue
            ix, iy = float(ib.get("x", 0)), float(ib.get("y", 0))
            iw, ih = float(ib.get("w", 0)), float(ib.get("h", 0))
            ix2, iy2 = ix + iw, iy + ih
            if ix >= sx and iy >= sy and ix2 <= sx2 and iy2 <= sy2:
                contained_image += 1

        aligned = len(outside_text) == 0
        if not aligned:
            total_misaligned += 1
        total_text_outside += len(outside_text)

        # Text union bbox
        from photo2slide.phase5.panel_ir import compute_panel_bbox
        text_union = compute_panel_bbox(text_bboxes, pad_lr=0, pad_tb=0) if text_bboxes else None

        panel_details.append({
            "panel_id": shape.get("metadata", {}).get("primitive_id", shape.get("id", "?")),
            "shape_id": shape.get("id", "?"),
            "panel_bbox": {"x": round(sx, 4), "y": round(sy, 4),
                           "w": round(sw, 4), "h": round(sh, 4)},
            "contained_text_count": contained_text,
            "outside_text_count": len(outside_text),
            "outside_text_ids": outside_text,
            "contained_image_count": contained_image,
            "text_union_bbox": text_union,
            "alignment_ok": aligned,
        })

    summary = {
        "panel_count": len(panel_details),
        "misaligned_panel_count": total_misaligned,
        "text_outside_panel_count": total_text_outside,
        "image_outside_panel_count": total_image_outside,
        "alignment_ok": total_misaligned == 0 and len(panel_details) > 0,
        "panels": panel_details,
    }
    return summary
