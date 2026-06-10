"""Tests for structure_score and visual_score."""

from photo2slide.eval.structure_score import compute_structure_score, compute_visual_score


def _base_si():
    return {"elements": [{"id": "el_1", "kind": "text"}, {"id": "el_2", "kind": "image"}]}


def _base_report():
    return {
        "rendered_element_count": 2, "text_element_count": 1,
        "image_element_count": 1, "missing_asset_count": 0,
        "failed_element_count": 0, "bbox_out_of_bounds_count": 0,
        "text_overflow_risk_count": 0, "large_font_count": 0,
    }


def test_structure_score_perfect():
    ss = compute_structure_score(slide_ir=_base_si(), render_report=_base_report(), pptx_elements=[])
    assert ss["score"] == 1.0
    assert ss["deductions"] == []


def test_structure_score_missing_asset():
    r = dict(_base_report(), missing_asset_count=1)
    ss = compute_structure_score(slide_ir=_base_si(), render_report=r, pptx_elements=[])
    assert ss["score"] < 1.0
    assert len(ss["deductions"]) >= 1


def test_structure_score_failed_element():
    r = dict(_base_report(), failed_element_count=1)
    ss = compute_structure_score(slide_ir=_base_si(), render_report=r, pptx_elements=[])
    assert ss["score"] < 1.0


def test_visual_score_diagnostic():
    metrics = {"simple_ssim": 0.8, "edge_similarity": 0.7, "mae": 0.05}
    vs = compute_visual_score(metrics)
    assert 0 <= vs["score"] <= 1.0
    assert "note" in vs
