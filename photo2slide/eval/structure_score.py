"""Structure score — checks that PPTX element counts match SlideIR."""

from __future__ import annotations

from typing import Any


def compute_structure_score(
    *,
    slide_ir: dict[str, Any],
    render_report: dict[str, Any],
    pptx_elements: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute a structural fidelity score (max 1.0).

    Deductions:
    - element count mismatch: -0.20
    - text count mismatch: -0.15
    - image count mismatch: -0.15
    - missing_asset_count > 0: -0.10 each, cap -0.30
    - failed_element_count > 0: -0.20 each, cap -0.40
    - bbox_out_of_bounds > 0: -0.05 each, cap -0.20
    - text_overflow_risk > 0: -0.05 each, cap -0.20
    - large_font_count > 0: -0.05 each, cap -0.20
    """
    deductions: list[dict[str, Any]] = []
    score = 1.0

    sir_elements = slide_ir.get("elements", [])
    sir_text = sum(1 for e in sir_elements if e.get("kind") == "text")
    sir_image = sum(1 for e in sir_elements if e.get("kind") == "image")
    rendered = render_report.get("rendered_element_count", 0)
    rendered_text = render_report.get("text_element_count", 0)
    rendered_image = render_report.get("image_element_count", 0)

    # Element count
    if sir_elements and rendered != len(sir_elements):
        deductions.append({"reason": "element_count_mismatch", "penalty": 0.20,
                           "expected": len(sir_elements), "actual": rendered})
        score -= 0.20

    # Text
    if sir_text != rendered_text:
        deductions.append({"reason": "text_count_mismatch", "penalty": 0.15,
                           "expected": sir_text, "actual": rendered_text})
        score -= 0.15

    # Image
    if sir_image != rendered_image:
        deductions.append({"reason": "image_count_mismatch", "penalty": 0.15,
                           "expected": sir_image, "actual": rendered_image})
        score -= 0.15

    # Missing assets
    ma = render_report.get("missing_asset_count", 0)
    if ma > 0:
        penalty = min(0.30, ma * 0.10)
        deductions.append({"reason": "missing_asset", "penalty": penalty, "count": ma})
        score -= penalty

    # Failed elements
    fe = render_report.get("failed_element_count", 0)
    if fe > 0:
        penalty = min(0.40, fe * 0.20)
        deductions.append({"reason": "failed_element", "penalty": penalty, "count": fe})
        score -= penalty

    # Bbox out of bounds
    oob = render_report.get("bbox_out_of_bounds_count", 0)
    if oob > 0:
        penalty = min(0.20, oob * 0.05)
        deductions.append({"reason": "bbox_out_of_bounds", "penalty": penalty, "count": oob})
        score -= penalty

    # Overflow risk
    ovf = render_report.get("text_overflow_risk_count", 0)
    if ovf > 0:
        penalty = min(0.20, ovf * 0.05)
        deductions.append({"reason": "text_overflow_risk", "penalty": penalty, "count": ovf})
        score -= penalty

    # Large font
    lf = render_report.get("large_font_count", 0)
    if lf > 0:
        penalty = min(0.20, lf * 0.05)
        deductions.append({"reason": "large_font", "penalty": penalty, "count": lf})
        score -= penalty

    score = max(0.0, round(score, 4))

    return {
        "score": score,
        "max_score": 1.0,
        "deductions": deductions,
        "checks": {
            "element_count_match": not deductions or all(d["reason"] != "element_count_mismatch" for d in deductions),
            "text_count_match": sir_text == rendered_text,
            "image_count_match": sir_image == rendered_image,
            "missing_asset_count": ma,
            "failed_element_count": fe,
            "bbox_out_of_bounds_count": oob,
            "text_overflow_risk_count": ovf,
            "large_font_count": lf,
        },
    }


# ---------------------------------------------------------------------------
# Visual score (simple weighted combination)
# ---------------------------------------------------------------------------


def compute_visual_score(metrics: dict[str, Any]) -> dict[str, Any]:
    """Combine image metrics into a diagnostic visual score (0–1).

    Weights: simple_ssim 0.5, edge_similarity 0.3, mae (inverted) 0.2.
    """
    raw = {}
    ssim = metrics.get("simple_ssim")
    edge = metrics.get("edge_similarity")
    mae = metrics.get("mae")

    if ssim is not None and isinstance(ssim, (int, float)):
        raw["ssim_term"] = max(0.0, min(1.0, float(ssim)))
    else:
        raw["ssim_term"] = 0.5

    if edge is not None and isinstance(edge, (int, float)):
        raw["edge_term"] = max(0.0, min(1.0, float(edge)))
    else:
        raw["edge_term"] = 0.5

    if mae is not None and isinstance(mae, (int, float)) and mae > 0:
        raw["mae_term"] = max(0.0, 1.0 - float(mae) * 3.0)
    else:
        raw["mae_term"] = 0.5

    score = round(raw["ssim_term"] * 0.5 + raw["edge_term"] * 0.3 + raw["mae_term"] * 0.2, 4)
    score = max(0.0, min(1.0, score))

    return {
        "score": score,
        "metrics": {"simple_ssim": ssim, "edge_similarity": edge, "mae": mae},
        "terms": raw,
        "note": "visual_score is diagnostic only in Phase 4 v1",
    }
