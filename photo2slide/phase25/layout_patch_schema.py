"""Phase 2.5: LayoutIR repair patch schema v1.

Kimi output must conform to this schema. Backend validates before applying.
Only geometry repair on text/image/table bboxes is allowed.
"""

from __future__ import annotations

from typing import Any

SCHEMA_VERSION = "layout_ir_repair_patch_v1"

ALLOWED_OPS = {
    "translate_element", "translate_elements",
    "resize_element_bbox", "scale_group",
    "align_group_left", "align_group_right",
    "align_group_top", "align_group_bottom",
    "snap_element_to_region", "apply_global_transform",
}

FORBIDDEN_KEYWORDS = [
    "modify_text", "delete_text", "delete_image", "replace_image",
    "replace_asset", "modify_asset", "create_text", "create_image",
    "create_table", "create_shape", "panel_border", "panel_background",
    "visual_primitive", "ocr", "table_html", "asset_path",
]

MAX_DX_DY = 1.0  # inch
MIN_SCALE = 0.75
MAX_SCALE = 1.25
MAX_OPS = 12
MAX_ELEMENT_RESIZE = 5


def validate_patch(patch: dict[str, Any]) -> tuple[bool, str | None]:
    """Validate a Kimi-proposed LayoutIR repair patch."""
    if not isinstance(patch, dict):
        return False, "patch_must_be_json_object"
    if patch.get("schema_version") != SCHEMA_VERSION:
        return False, f"wrong_schema: {patch.get('schema_version')}"

    ops = patch.get("operations", [])
    if not isinstance(ops, list):
        return False, "operations_must_be_list"
    if len(ops) > MAX_OPS:
        return False, f"too_many_ops (max {MAX_OPS}, got {len(ops)})"

    element_resizes = 0
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            return False, f"op[{i}]_not_dict"
        op_name = op.get("op", "")
        if op_name not in ALLOWED_OPS:
            return False, f"op[{i}]_not_allowed: {op_name!r}"

        # Check forbidden keywords
        reason = str(op.get("reason", ""))
        for kw in FORBIDDEN_KEYWORDS:
            if kw in reason.lower():
                return False, f"op[{i}]_forbidden: {kw!r}"

        # Validate bounds on dx/dy
        if op_name in ("translate_element", "translate_elements"):
            dx = abs(float(op.get("dx", 0)))
            dy = abs(float(op.get("dy", 0)))
            if dx > MAX_DX_DY or dy > MAX_DX_DY:
                return False, f"op[{i}]_dx_dy_exceeds_limit"

        # Validate scale bounds
        if op_name in ("scale_group", "apply_global_transform"):
            sx = float(op.get("scale_x", 1.0))
            sy = float(op.get("scale_y", 1.0))
            if not (MIN_SCALE <= sx <= MAX_SCALE):
                return False, f"op[{i}]_scale_x_out_of_range"
            if not (MIN_SCALE <= sy <= MAX_SCALE):
                return False, f"op[{i}]_scale_y_out_of_range"

        # Count element-level resizes
        if op_name == "resize_element_bbox":
            element_resizes += 1

    if element_resizes > MAX_ELEMENT_RESIZE:
        return False, f"too_many_element_resizes ({element_resizes} > {MAX_ELEMENT_RESIZE})"

    return True, None
