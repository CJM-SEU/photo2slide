"""Phase 5A v8.5: Snap VLM primitive bboxes to deterministic element clusters.

VLM decides intent (should there be a panel_border here?), but the
backend determines the exact geometry from SlideIR element clustering.
"""

from __future__ import annotations

from typing import Any


def _bbox_iou(a: dict[str, float], b: dict[str, float]) -> float:
    ax, ay, aw, ah = a["x"], a["y"], a["w"], a["h"]
    bx, by, bw, bh = b["x"], b["y"], b["w"], b["h"]
    ax2, ay2 = ax + aw, ay + ah
    bx2, by2 = bx + bw, by + bh
    ix = max(ax, bx)
    iy = max(ay, by)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    if ix2 <= ix or iy2 <= iy:
        return 0.0
    inter = (ix2 - ix) * (iy2 - iy)
    area_a = max(aw * ah, 1e-9)
    area_b = max(bw * bh, 1e-9)
    return inter / (area_a + area_b - inter)


def find_best_panel_candidate(
    primitive_bbox: dict[str, float],
    panel_candidates: list[dict[str, Any]],
    min_iou: float = 0.05,
) -> dict[str, Any] | None:
    """Find the panel candidate that best overlaps with a primitive bbox."""
    best = None
    best_iou = min_iou - 0.001
    for pc in panel_candidates:
        pb = pc.get("bbox", {})
        if not pb:
            continue
        iou = _bbox_iou(primitive_bbox, pb)
        if iou > best_iou:
            best_iou = iou
            best = pc
    return best


def snap_primitive_to_elements(
    primitive: dict[str, Any],
    slide_ir: dict[str, Any],
    panel_candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Snap a VLM primitive bbox to the nearest element cluster.

    Returns ``(updated_primitive, snap_info)``.

    Only panel_border, panel_background, background_block, decorative_block
    are eligible for snapping.

    Snap rules:
    - panel_border / panel_background: snap to best panel candidate; no-snap
      → panel_border is kept with warning, panel_background is dropped.
    - background_block / decorative_block: no-snap → dropped.
    """
    role = primitive.get("role", "")
    if role not in ("panel_border", "panel_background", "background_block",
                     "decorative_block"):
        return primitive, {"snapped": False, "reason": "role_not_eligible"}

    prim_bbox = primitive.get("bbox")
    if not prim_bbox:
        return primitive, {"snapped": False, "reason": "no_bbox"}

    # Try to match a panel candidate
    matched = find_best_panel_candidate(prim_bbox, panel_candidates)
    if matched:
        snapped = dict(primitive)
        snapped["bbox"] = dict(matched["bbox"])
        snapped["metadata"] = dict(snapped.get("metadata", {}))
        snapped["metadata"]["snapped_to"] = matched.get("id", "?")
        snapped["metadata"]["snap_source"] = "panel_candidate"
        snapped["metadata"]["element_ids"] = matched.get("element_ids", [])
        snap_info = {"snapped": True, "reason": "snapped_to_panel_candidate",
                     "panel_id": matched["id"]}
        return snapped, snap_info

    # No panel match: behavior depends on role
    if role == "panel_border":
        # Keep as-is but flag
        info = {"snapped": False, "reason": "no_snap_kept_as_is"}
        return primitive, info
    else:
        # panel_background / background_block / decorative_block → drop
        info = {"snapped": False, "reason": "no_snap_dropped"}
        return primitive, info


def snap_all_primitives(
    primitives: list[dict[str, Any]],
    slide_ir: dict[str, Any],
    panel_candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Snap all eligible primitives to element clusters.

    Returns ``(updated_primitives, snap_report)``.
    """
    report: dict[str, Any] = {
        "snap_enabled": True,
        "panel_border_snap_count": 0,
        "panel_border_no_snap_count": 0,
        "panel_background_snap_count": 0,
        "panel_background_drop_no_snap_count": 0,
        "background_block_drop_no_snap_count": 0,
        "decorative_block_drop_no_snap_count": 0,
    }

    kept: list[dict[str, Any]] = []
    for p in primitives:
        updated, info = snap_primitive_to_elements(p, slide_ir, panel_candidates)

        if info["reason"] == "no_snap_dropped":
            role = p.get("role", "")
            if role == "panel_background":
                report["panel_background_drop_no_snap_count"] += 1
            elif role == "background_block":
                report["background_block_drop_no_snap_count"] += 1
            else:
                report["decorative_block_drop_no_snap_count"] += 1
            continue  # dropped

        # Count snaps
        role = p.get("role", "")
        if info.get("snapped"):
            if role == "panel_border":
                report["panel_border_snap_count"] += 1
            elif role == "panel_background":
                report["panel_background_snap_count"] += 1
        else:
            if role == "panel_border":
                report["panel_border_no_snap_count"] += 1

        kept.append(updated)

    return kept, report
