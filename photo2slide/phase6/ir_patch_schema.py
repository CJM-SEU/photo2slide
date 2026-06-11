"""Phase 6: IR Repair Patch Schema v1.

Kimi agent output must conform to this schema. Backend validates before applying.
"""

from __future__ import annotations

from typing import Any

SCHEMA_VERSION = "ir_repair_patch_v1"

ALLOWED_OPS = {
    "drop_shape",
    "adjust_shape_bbox",
    "adjust_shape_style",
    "merge_panel_border",
    "drop_panel_background",
    "convert_panel_background_to_border",
    "select_panel_candidate",
    "disable_force_border_for_candidate",
}

FORBIDDEN_KEYWORDS = [
    "text", "ocr", "image_asset", "table_asset", "reconstruct", "redraw",
    "rewrite", "modify_text", "delete_text", "delete_image", "move_element",
    "asset_path", "asset_abs_path",
]


def validate_patch(patch: dict[str, Any]) -> tuple[bool, str | None]:
    """Validate a Kimi-proposed IR repair patch.

    Returns ``(is_valid, error_reason)``.
    """
    if not isinstance(patch, dict):
        return False, "patch_must_be_json_object"

    if patch.get("schema_version") != SCHEMA_VERSION:
        return False, f"wrong_schema: {patch.get('schema_version')}"

    ops = patch.get("operations", [])
    if not isinstance(ops, list):
        return False, "operations_must_be_list"

    if len(ops) > 20:
        return False, "too_many_operations (max 20)"

    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            return False, f"op[{i}]_not_dict"

        op_name = op.get("op", "")
        if op_name not in ALLOWED_OPS:
            return False, f"op[{i}]_not_allowed: {op_name!r}"

        # Check for forbidden keywords in target_id and reason
        target_id = str(op.get("target_id", ""))
        reason = str(op.get("reason", ""))
        combined = (target_id + " " + reason).lower()
        for kw in FORBIDDEN_KEYWORDS:
            if kw in combined:
                return False, f"op[{i}]_forbidden_keyword: {kw!r}"

    return True, None


def build_empty_patch(run_id: str = "vlm") -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "diagnosis": {"overboxing": False, "missing_border": False,
                      "misaligned_border": False, "reason": "no changes needed"},
        "operations": [],
        "expected_effect": {"panel_border_count_after": 0, "overboxing_reduced": False},
    }
