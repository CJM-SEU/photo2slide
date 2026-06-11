"""Phase 6: Apply IR repair patch to SlideIR."""

from __future__ import annotations

from typing import Any


def apply_patch(
    slide_ir: dict[str, Any],
    patch: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply validated repair patch to an enhanced SlideIR.

    Returns ``(updated_slide_ir, report)``.
    """
    import copy
    si = copy.deepcopy(slide_ir)
    elements = si.get("elements", [])

    applied = 0
    rejected = 0
    warnings: list[dict] = []

    for op in patch.get("operations", []):
        op_name = op.get("op", "")
        target_id = op.get("target_id", "")

        if op_name == "drop_shape":
            target = _find_element(elements, target_id)
            if target and target.get("kind") == "shape":
                elements.remove(target)
                applied += 1
            else:
                rejected += 1
                warnings.append({"op": "drop_shape", "target": target_id, "reason": "not_found_or_not_shape"})

        elif op_name == "adjust_shape_bbox":
            target = _find_element(elements, target_id)
            new_bbox = op.get("bbox", {})
            if target and target.get("kind") == "shape" and new_bbox:
                target["bbox"] = {k: round(float(v), 4) for k, v in new_bbox.items()}
                applied += 1
            else:
                rejected += 1

        elif op_name == "drop_panel_background":
            target = _find_element(elements, target_id)
            if target and target.get("kind") == "shape" and target.get("metadata", {}).get("role") == "panel_background":
                elements.remove(target)
                applied += 1
            else:
                rejected += 1

        elif op_name == "merge_panel_border":
            ids_to_merge = op.get("merge_ids", [target_id])
            merged = _merge_borders(elements, ids_to_merge)
            if merged:
                for eid in ids_to_merge[1:]:
                    t = _find_element(elements, eid)
                    if t: elements.remove(t)
                applied += 1
            else:
                rejected += 1

        else:
            # adjust_shape_style, select_panel_candidate, disable_force_border_for_candidate
            # are informational ops, mark as applied if target exists
            if _find_element(elements, target_id):
                applied += 1
            else:
                rejected += 1

    si["elements"] = elements

    report = {
        "patch_applied": True,
        "operations_applied": applied,
        "operations_rejected": rejected,
        "warnings": warnings,
    }
    return si, report


def _find_element(elements: list, eid: str) -> dict | None:
    for el in elements:
        if el.get("id") == eid:
            return el
    return None


def _merge_borders(elements: list, ids: list) -> bool:
    """Merge multiple panel_border shapes into one union bbox."""
    bboxes = []
    for eid in ids:
        el = _find_element(elements, eid)
        if el and el.get("kind") == "shape" and el.get("bbox"):
            bboxes.append(el["bbox"])
    if len(bboxes) < 2:
        return False
    x0 = min(float(b["x"]) for b in bboxes)
    y0 = min(float(b["y"]) for b in bboxes)
    x1 = max(float(b["x"]) + float(b["w"]) for b in bboxes)
    y1 = max(float(b["y"]) + float(b["h"]) for b in bboxes)
    first = _find_element(elements, ids[0])
    if first:
        first["bbox"] = {"x": round(x0, 4), "y": round(y0, 4),
                         "w": round(x1 - x0, 4), "h": round(y1 - y0, 4)}
    return True
