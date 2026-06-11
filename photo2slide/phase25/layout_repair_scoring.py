"""Phase 2.5: Layout repair scoring — assess improvement after patch."""

from __future__ import annotations

from typing import Any


def compute_repair_score(
    slide_ir: dict[str, Any],
    overboxing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute layout repair quality score."""
    from photo2slide.phase25.layout_audit import audit_layout

    audit = audit_layout(slide_ir)

    bounds_score = 1.0 if audit["out_of_bounds_count"] == 0 else max(0.3, 1.0 - 0.1 * audit["out_of_bounds_count"])
    overlap_score = 1.0 if audit["overlap_risk_count"] == 0 else 0.7
    size_score = 1.0 - 0.1 * audit["tiny_text_box_count"] - 0.15 * audit["huge_text_box_count"]
    margin_score = 0.6 if audit["large_empty_margin_risk"] else 1.0

    overall = round(
        0.30 * bounds_score + 0.25 * overlap_score + 0.25 * size_score + 0.20 * margin_score,
        4,
    )

    quality_threshold = 0.78
    passed_gate = overall >= quality_threshold and audit["out_of_bounds_count"] == 0

    return {
        "layout_repair_score": overall,
        "score_components": {
            "bounds_score": round(bounds_score, 4),
            "overlap_score": round(overlap_score, 4),
            "size_score": round(size_score, 4),
            "margin_score": round(margin_score, 4),
        },
        "quality_gate_passed": passed_gate,
        "quality_threshold": quality_threshold,
        "improved": overall > 0.6,
    }
