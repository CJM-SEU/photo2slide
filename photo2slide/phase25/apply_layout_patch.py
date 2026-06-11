"""Phase 2.5: Apply LayoutIR repair patch to SlideIR.

Only geometry changes — no text/image/table content modification.
"""

from __future__ import annotations

import copy
from typing import Any


def apply_patch(
    slide_ir: dict[str, Any],
    patch: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply validated repair patch. Returns (updated_si, report)."""
    si = copy.deepcopy(slide_ir)
    elements = si.get("elements", [])

    slide_w = float(si.get("slide", {}).get("width", 13.333333))
    slide_h = float(si.get("slide", {}).get("height", 7.5))

    applied = 0
    rejected = 0
    warnings: list[dict] = []

    for op in patch.get("operations", []):
        op_name = op.get("op", "")

        if op_name == "translate_element":
            ok = _translate(op.get("target_id", ""), op, elements, warnings)
        elif op_name == "translate_elements":
            ok = _translate_many(op.get("target_ids", []), op, elements, warnings)
        elif op_name == "resize_element_bbox":
            ok = _resize(op.get("target_id", ""), op, elements, slide_w, slide_h, warnings)
        elif op_name == "scale_group":
            ok = _scale_group(op.get("target_ids", []), op, elements, warnings)
        elif op_name == "apply_global_transform":
            ok = _global_transform(op, elements, slide_w, slide_h, warnings)
        else:
            ok = True  # informational ops

        if ok:
            applied += 1
        else:
            rejected += 1

    si["elements"] = elements

    return si, {
        "patch_applied": True,
        "operations_applied": applied,
        "operations_rejected": rejected,
        "warnings": warnings,
    }


def _find(elements: list, eid: str) -> dict | None:
    for el in elements:
        if el.get("id") == eid:
            return el
    return None


def _translate(eid: str, op: dict, elements: list, warnings: list) -> bool:
    el = _find(elements, eid)
    if not el:
        warnings.append({"op": "translate", "id": eid, "reason": "not_found"})
        return False
    if el.get("kind") not in ("text", "image"):
        warnings.append({"op": "translate", "id": eid, "reason": "not_content_element"})
        return False
    bbox = el.get("bbox", {})
    bbox["x"] = round(max(0, float(bbox.get("x", 0)) + float(op.get("dx", 0))), 4)
    bbox["y"] = round(max(0, float(bbox.get("y", 0)) + float(op.get("dy", 0))), 4)
    return True


def _translate_many(eids: list, op: dict, elements: list, warnings: list) -> bool:
    ok = True
    for eid in eids:
        if not _translate(eid, op, elements, warnings):
            ok = False
    return ok


def _resize(eid: str, op: dict, elements: list, sw: float, sh: float, warnings: list) -> bool:
    el = _find(elements, eid)
    if not el:
        return False
    if el.get("kind") not in ("text", "image"):
        return False
    new = op.get("bbox", {})
    if not new:
        return False
    clamped = {
        "x": round(max(0.0, min(sw, float(new.get("x", 0)))), 4),
        "y": round(max(0.0, min(sh, float(new.get("y", 0)))), 4),
        "w": round(max(0.01, min(sw, float(new.get("w", 1)))), 4),
        "h": round(max(0.01, min(sh, float(new.get("h", 1)))), 4),
    }
    el["bbox"] = clamped
    return True


def _scale_group(eids: list, op: dict, elements: list, warnings: list) -> bool:
    if not eids:
        return False
    anchor = op.get("anchor", "center")
    sx = float(op.get("scale_x", 1.0))
    sy = float(op.get("scale_y", 1.0))
    if not (0.75 <= sx <= 1.25 and 0.75 <= sy <= 1.25):
        return False

    group = [el for el in elements if el.get("id") in eids]
    if not group:
        return False

    # Compute group bounds
    x0 = min(float(el["bbox"]["x"]) for el in group)
    y0 = min(float(el["bbox"]["y"]) for el in group)
    x1 = max(float(el["bbox"]["x"]) + float(el["bbox"].get("w", 0)) for el in group)
    y1 = max(float(el["bbox"]["y"]) + float(el["bbox"].get("h", 0)) for el in group)
    cx = (x0 + x1) / 2
    cy = (y0 + y1) / 2

    for el in group:
        b = el["bbox"]
        if anchor == "center":
            ex = float(b["x"]) + float(b.get("w", 0)) / 2
            ey = float(b["y"]) + float(b.get("h", 0)) / 2
            new_cx = cx + (ex - cx) * sx
            new_cy = cy + (ey - cy) * sy
            new_w = max(0.01, float(b.get("w", 0)) * sx)
            new_h = max(0.01, float(b.get("h", 0)) * sy)
            b["x"] = round(new_cx - new_w / 2, 4)
            b["y"] = round(new_cy - new_h / 2, 4)
            b["w"] = round(new_w, 4)
            b["h"] = round(new_h, 4)

    return True


def _global_transform(op: dict, elements: list, sw: float, sh: float, warnings: list) -> bool:
    dx = float(op.get("dx", 0))
    dy = float(op.get("dy", 0))
    sx = float(op.get("scale_x", 1.0))
    sy = float(op.get("scale_y", 1.0))
    kinds = set(op.get("target_kinds", ["text", "image", "table"]))
    anchor = op.get("anchor", "slide_center")
    cx = sw / 2
    cy = sh / 2

    if not (0.75 <= sx <= 1.25 and 0.75 <= sy <= 1.25):
        return False
    if abs(dx) > 1.0 or abs(dy) > 1.0:
        return False

    for el in elements:
        if el.get("kind") not in kinds:
            continue
        b = el.get("bbox", {})
        if not b:
            continue
        # Translate
        b["x"] = round(float(b.get("x", 0)) + dx, 4)
        b["y"] = round(float(b.get("y", 0)) + dy, 4)
        # Scale from slide center
        if anchor == "slide_center":
            ex = float(b["x"]) + float(b.get("w", 0)) / 2
            ey = float(b["y"]) + float(b.get("h", 0)) / 2
            new_cx = cx + (ex - cx) * sx
            new_cy = cy + (ey - cy) * sy
            new_w = max(0.01, float(b.get("w", 0)) * sx)
            new_h = max(0.01, float(b.get("h", 0)) * sy)
            b["x"] = round(new_cx - new_w / 2, 4)
            b["y"] = round(new_cy - new_h / 2, 4)
            b["w"] = round(new_w, 4)
            b["h"] = round(new_h, 4)
    return True
