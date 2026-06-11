"""Phase 6: Repair scoring — assess improvement after applying a repair patch."""

from __future__ import annotations

from typing import Any


def compute_repair_score(
    before_slide_ir: dict[str, Any],
    after_slide_ir: dict[str, Any],
    overboxing_before: dict[str, Any] | None = None,
    overboxing_after: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute repair quality score after applying a patch."""

    def _shape_count(si: dict) -> int:
        return sum(1 for e in si.get("elements", []) if e.get("kind") == "shape")

    def _border_count(si: dict) -> int:
        return sum(1 for e in si.get("elements", [])
                   if e.get("kind") == "shape" and e.get("metadata", {}).get("role") == "panel_border")

    before_shapes = _shape_count(before_slide_ir)
    after_shapes = _shape_count(after_slide_ir)
    before_borders = _border_count(before_slide_ir)
    after_borders = _border_count(after_slide_ir)

    # Overboxing score: fewer borders closer to reasonable range
    overboxing_score = 1.0
    if before_borders > 6:
        if after_borders < before_borders:
            overboxing_score = min(1.0, 0.5 + 0.5 * (before_borders - after_borders) / max(before_borders, 1))
        else:
            overboxing_score = 0.3
    elif after_borders <= 6:
        overboxing_score = 1.0

    # Shape count score: not excessively adding shapes
    if after_shapes > before_shapes * 2:
        shape_score = 0.3
    elif after_shapes > before_shapes:
        shape_score = 0.7
    else:
        shape_score = 1.0

    # Panel alignment score
    alignment_score = 1.0
    if overboxing_after:
        risk = overboxing_after.get("overboxing_risk", False)
        single_text = overboxing_after.get("single_text_panel_count", 0)
        alignment_score = 0.4 if risk else (0.8 if single_text > 2 else 1.0)

    overall = round(
        0.40 * overboxing_score + 0.30 * shape_score + 0.30 * alignment_score,
        4
    )

    improved = (overall > 0.6 and (not overboxing_before or (
        overboxing_before.get("panel_border_count", 99) > after_borders)))

    return {
        "repair_score": overall,
        "score_components": {
            "overboxing_score": overboxing_score,
            "shape_count_score": shape_score,
            "panel_alignment_score": alignment_score,
        },
        "improved": improved,
        "before_shape_count": before_shapes,
        "after_shape_count": after_shapes,
        "before_border_count": before_borders,
        "after_border_count": after_borders,
    }
