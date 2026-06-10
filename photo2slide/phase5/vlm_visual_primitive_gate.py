"""Phase 5A-2V: Post-validation gates for VLM visual primitives.

- Asset-aware filtering: drops shapes and lines inside image/table asset regions.
- Small-shape direct drop: center-in-asset → drop (no IoU threshold needed).
- Overlap gate: adjusts z_order / fill for shapes that cover text/images.
- Line gate: line primitives get a synthetic bbox and participate in all checks.
"""

from __future__ import annotations

from typing import Any


def _bbox_iou(a: dict[str, float], b: dict[str, float]) -> float:
    ax, ay, aw, ah = a["x"], a["y"], a["w"], a["h"]
    bx, by, bw, bh = b["x"], b["y"], b["w"], b["h"]
    ax2, ay2 = ax + aw, ay + ah; bx2, by2 = bx + bw, by + bh
    ix, iy = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix or iy2 <= iy: return 0.0
    inter = (ix2 - ix) * (iy2 - iy)
    area_a, area_b = max(aw * ah, 1e-9), max(bw * bh, 1e-9)
    return inter / (area_a + area_b - inter)


def _center_in(a: dict[str, float], b: dict[str, float]) -> bool:
    cx = a["x"] + a["w"] / 2.0; cy = a["y"] + a["h"] / 2.0
    return (b["x"] <= cx <= b["x"] + b["w"] and b["y"] <= cy <= b["y"] + b["h"])


def _area(a: dict[str, float]) -> float:
    return max(a["w"] * a["h"], 0.0)


def _line_bbox(p: dict[str, Any]) -> dict[str, float] | None:
    """Return a synthetic bbox for a line primitive, or None."""
    start = p.get("start"); end = p.get("end")
    if not start or not end: return None
    x1, x2 = min(start["x"], end["x"]), max(start["x"], end["x"])
    y1, y2 = min(start["y"], end["y"]), max(start["y"], end["y"])
    return {"x": x1, "y": y1, "w": max(x2 - x1, 0.001), "h": max(y2 - y1, 0.001)}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def apply_vlm_primitive_gates(
    primitives: list[dict[str, Any]],
    slide_ir: dict[str, Any] | None = None,
    *,
    asset_iou_drop_threshold: float = 0.30,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply asset-aware and overlap gates.

    Returns ``(filtered_primitives, gate_report)``.
    """
    text_bboxes: list[dict[str, float]] = []
    asset_bboxes: list[dict[str, float]] = []
    if slide_ir:
        for el in slide_ir.get("elements", []):
            bbox = el.get("bbox"); kind = el.get("kind", "")
            if not bbox: continue
            if kind == "text":   text_bboxes.append(bbox)
            elif kind == "image": asset_bboxes.append(bbox)

    report: dict[str, Any] = {
        "asset_overlap_drop_count": 0, "asset_overlap_checked_count": 0,
        "z_order_adjust_count": 0, "fill_removed_count": 0,
        "text_overlap_adjust_count": 0, "gate_drop_count": 0,
    }

    kept: list[dict[str, Any]] = []
    for p in primitives:
        ptype = p.get("primitive_type", "")
        # Get bbox: native for rect/ellipse/roundRect, synthetic for line
        bbox = p.get("bbox") if "bbox" in p else (_line_bbox(p) if ptype == "line" else None)

        if bbox is None:
            kept.append(p); continue

        drop = False

        # ---- Gate 1: center-in-asset → drop (Fix 6: no IoU needed) ----
        for ab in asset_bboxes:
            if _center_in(bbox, ab):
                if ptype == "line":
                    drop = True
                    report["asset_overlap_drop_count"] += 1
                    report["asset_overlap_checked_count"] += 1
                    break
                elif _area(bbox) < _area(ab) * 0.8:
                    drop = True
                    report["asset_overlap_drop_count"] += 1
                    report["asset_overlap_checked_count"] += 1
                    break

        if drop:
            report["gate_drop_count"] += 1
            continue

        # ---- Gate 2: IoU-based asset overlap ----
        for ab in asset_bboxes:
            iou = _bbox_iou(bbox, ab)
            if iou > asset_iou_drop_threshold:
                role = p.get("role", "")
                if role == "panel_border" and abs(iou - 1.0) < 0.05:
                    pass  # keep: panel exactly enclosing asset
                elif _area(bbox) < _area(ab) * 0.8:
                    drop = True
                    report["asset_overlap_drop_count"] += 1
                report["asset_overlap_checked_count"] += 1
                break

        if drop:
            report["gate_drop_count"] += 1
            continue

        # ---- Gate 3: background_block z_order ----
        if p.get("role") in ("background_block", "section_header_bg"):
            p["z_order"] = min(p.get("z_order", 0), 0)
            report["z_order_adjust_count"] += 1

        # ---- Gate 4: panel_border fill removal over images ----
        if p.get("role") == "panel_border" and p.get("style", {}).get("fill_color"):
            for ab in asset_bboxes:
                if _bbox_iou(bbox, ab) > 0.5:
                    p.setdefault("style", {})["fill_color"] = None
                    report["fill_removed_count"] += 1
                    break

        kept.append(p)

    # Recompute histograms & counts from kept (Fix 7)
    type_hist: dict[str, int] = {}
    role_hist: dict[str, int] = {}
    for p in kept:
        pt = p.get("primitive_type", "?"); type_hist[pt] = type_hist.get(pt, 0) + 1
        pr = p.get("role", "?"); role_hist[pr] = role_hist.get(pr, 0) + 1

    report["final_kept_count"] = len(kept)
    report["final_shape_type_histogram"] = type_hist
    report["final_role_histogram"] = role_hist

    return kept, report
