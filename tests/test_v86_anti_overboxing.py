"""Tests for v8.6: overboxing suppression, scoring, top-K, IR repair agent."""

import json
from pathlib import Path

import pytest


# ============================================================================
# Panel candidate scoring
# ============================================================================

_PANEL_SINGLE_TEXT = {
    "id": "panel_1", "role": "text_panel", "element_ids": ["t1"],
    "bbox": {"x": 1.0, "y": 0.5, "w": 3.0, "h": 0.3},
    "text_count": 1, "image_count": 0,
}
_PANEL_MIXED = {
    "id": "panel_2", "role": "mixed_content_panel", "element_ids": ["t2", "img1"],
    "bbox": {"x": 1.0, "y": 1.5, "w": 5.0, "h": 3.0},
    "text_count": 1, "image_count": 1,
}
_PANEL_MULTI_TEXT = {
    "id": "panel_3", "role": "text_panel", "element_ids": ["t3", "t4", "t5"],
    "bbox": {"x": 2.0, "y": 2.0, "w": 4.0, "h": 2.5},
    "text_count": 3, "image_count": 0,
}


def test_panel_candidate_scoring_penalizes_single_text():
    from photo2slide.phase5.panel_candidate_scoring import score_panel_candidate
    _, score = score_panel_candidate(_PANEL_SINGLE_TEXT)
    assert score < 0.45  # below default threshold


def test_panel_candidate_scoring_rewards_mixed_text_image():
    from photo2slide.phase5.panel_candidate_scoring import score_panel_candidate
    _, score = score_panel_candidate(_PANEL_MIXED)
    assert score >= 0.45


def test_panel_candidate_topk_limits_panel_count():
    from photo2slide.phase5.panel_candidate_scoring import filter_and_rank_panels
    # Create 10 low-score single-text panels
    panels = [dict(_PANEL_SINGLE_TEXT, id=f"p_{i}") for i in range(10)]
    filtered, report = filter_and_rank_panels(panels, max_panels=6, score_threshold=0.0)
    assert len(filtered) == 6
    assert report["panel_candidate_topk_applied"] is True


def test_panel_candidate_threshold_filters_low_score():
    from photo2slide.phase5.panel_candidate_scoring import filter_and_rank_panels
    panels = [_PANEL_SINGLE_TEXT, _PANEL_MIXED, _PANEL_MULTI_TEXT]
    filtered, report = filter_and_rank_panels(panels, score_threshold=0.45)
    # single text < 0.45 → dropped; mixed + multi > 0.45 → kept
    assert len(filtered) < 3
    kept_roles = [p["role"] for p in filtered]
    assert "text_panel" not in kept_roles or "mixed_content_panel" in kept_roles


# ============================================================================
# Overboxing audit
# ============================================================================


def test_overboxing_detects_too_many_borders():
    from photo2slide.phase5.overboxing_audit import audit_overboxing
    panels = [dict(_PANEL_SINGLE_TEXT, id=f"p_{i}") for i in range(8)]
    result = audit_overboxing(panels, max_borders=6)
    assert result["overboxing_risk"] is True
    assert "panel_border_count_exceeds_limit" in result["overboxing_reasons"]


def test_overboxing_detects_single_text_panels():
    from photo2slide.phase5.overboxing_audit import audit_overboxing
    panels = [dict(_PANEL_SINGLE_TEXT, id=f"p_{i}") for i in range(4)]
    result = audit_overboxing(panels, max_borders=10)
    assert result["overboxing_risk"] is True
    assert "too_many_single_text_panels" in result["overboxing_reasons"]


def test_overboxing_detects_tiny_borders():
    from photo2slide.phase5.overboxing_audit import audit_overboxing
    panels = [dict(_PANEL_SINGLE_TEXT, id=f"p_{i}") for i in range(5)]
    result = audit_overboxing(panels, max_borders=10)
    assert result["overboxing_risk"] is True
    assert "too_many_tiny_borders" in result["overboxing_reasons"]


def test_overboxing_ok_when_reasonable():
    from photo2slide.phase5.overboxing_audit import audit_overboxing
    # Two small non-nested, non-tiny panels
    panels = [
        {"id": "p1", "role": "mixed_content_panel", "bbox": {"x": 1, "y": 2, "w": 2, "h": 1.5},
         "text_count": 2, "image_count": 1},
        {"id": "p2", "role": "image_panel", "bbox": {"x": 5, "y": 3, "w": 2, "h": 2},
         "text_count": 0, "image_count": 1},
    ]
    result = audit_overboxing(panels, max_borders=6)
    assert result["overboxing_risk"] is False


# ============================================================================
# Panel alignment report
# ============================================================================


def test_panel_alignment_report_contains_overboxing_fields(tmp_path: Path):
    from photo2slide.phase5.panel_alignment_audit import audit_panel_alignment
    from photo2slide.phase5.overboxing_audit import audit_overboxing

    si = {"elements": [
        {"id": "sh1", "kind": "shape", "shape_type": "rect",
         "bbox": {"x": 1, "y": 1, "w": 4, "h": 3},
         "metadata": {"role": "panel_border"}},
        {"id": "t1", "kind": "text", "text": "hi",
         "bbox": {"x": 1.2, "y": 1.3, "w": 3, "h": 2}},
    ]}
    panels = [{"id": "p1", "bbox": {"x": 1, "y": 1, "w": 4, "h": 3},
               "text_count": 1, "image_count": 0, "role": "text_panel"}]
    align = audit_panel_alignment(si, panels)
    ov = audit_overboxing(panels)
    assert "panel_count" in align
    assert "overboxing_risk" in ov


# ============================================================================
# IR patch schema
# ============================================================================


def test_ir_patch_schema_accepts_allowed_ops():
    from photo2slide.phase6.ir_patch_schema import validate_patch
    patch = {
        "schema_version": "ir_repair_patch_v1",
        "run_id": "test",
        "diagnosis": {"reason": "test"},
        "operations": [
            {"op": "drop_shape", "target_id": "shape_1", "reason": "overboxing"},
            {"op": "adjust_shape_bbox", "target_id": "shape_2", "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}, "reason": "align"},
        ],
        "expected_effect": {"panel_border_count_after": 0},
    }
    valid, err = validate_patch(patch)
    assert valid is True


def test_ir_patch_schema_rejects_text_modification():
    from photo2slide.phase6.ir_patch_schema import validate_patch
    patch = {
        "schema_version": "ir_repair_patch_v1",
        "run_id": "test",
        "diagnosis": {"reason": "test"},
        "operations": [
            {"op": "drop_shape", "target_id": "shape_1", "reason": "modify_text content"},
        ],
        "expected_effect": {},
    }
    valid, err = validate_patch(patch)
    assert valid is False
    assert "forbidden_keyword" in err


def test_ir_patch_schema_rejects_unknown_op():
    from photo2slide.phase6.ir_patch_schema import validate_patch
    patch = {
        "schema_version": "ir_repair_patch_v1",
        "run_id": "test",
        "diagnosis": {"reason": "test"},
        "operations": [
            {"op": "reconstruct_full_page", "target_id": "x", "reason": "test"},
        ],
        "expected_effect": {},
    }
    valid, err = validate_patch(patch)
    assert valid is False


# ============================================================================
# Apply IR patch
# ============================================================================


def test_apply_ir_patch_drops_shape():
    from photo2slide.phase6.apply_ir_patch import apply_patch
    si = {"elements": [
        {"id": "shape_1", "kind": "shape", "shape_type": "rect",
         "bbox": {"x": 1, "y": 1, "w": 1, "h": 1}, "metadata": {}},
        {"id": "t1", "kind": "text", "text": "keep",
         "bbox": {"x": 0, "y": 0, "w": 1, "h": 0.3}},
    ]}
    patch = {"schema_version": "ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {},
             "operations": [{"op": "drop_shape", "target_id": "shape_1", "reason": "overboxing"}]}
    updated, report = apply_patch(si, patch)
    assert len(updated["elements"]) == 1
    assert updated["elements"][0]["kind"] == "text"


def test_apply_ir_patch_adjusts_shape_bbox():
    from photo2slide.phase6.apply_ir_patch import apply_patch
    si = {"elements": [
        {"id": "shape_1", "kind": "shape", "shape_type": "rect",
         "bbox": {"x": 1, "y": 1, "w": 1, "h": 1}, "metadata": {}},
    ]}
    patch = {"schema_version": "ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {},
             "operations": [{"op": "adjust_shape_bbox", "target_id": "shape_1",
                             "bbox": {"x": 0.5, "y": 0.5, "w": 3, "h": 2}, "reason": "align"}]}
    updated, report = apply_patch(si, patch)
    assert updated["elements"][0]["bbox"]["x"] == 0.5
    assert updated["elements"][0]["bbox"]["w"] == 3.0


# ============================================================================
# force_panel_border defaults
# ============================================================================


def test_force_panel_border_disabled_by_default():
    from photo2slide.cli.run_phase5a_vlm_batch import build_parser, _bool_arg
    p = build_parser()
    args = p.parse_args(["--input-dir", "/tmp"])
    assert _bool_arg(args.phase5_force_panel_border) is False


def test_force_panel_border_requires_explicit_flag():
    from photo2slide.cli.run_phase5a_vlm_batch import build_parser, _bool_arg
    p = build_parser()
    args = p.parse_args(["--input-dir", "/tmp"])
    assert _bool_arg(args.phase5_force_panel_border) is False
    args2 = p.parse_args(["--input-dir", "/tmp", "--phase5-force-panel-border", "true"])
    assert _bool_arg(args2.phase5_force_panel_border) is True


# ============================================================================
# Repair scoring
# ============================================================================


def test_repair_scoring_improved_when_overboxing_reduced():
    from photo2slide.phase6.repair_scoring import compute_repair_score

    before = {"elements": [{"id": f"shape_{i}", "kind": "shape", "metadata": {"role": "panel_border"}}
                           for i in range(10)]}
    after = {"elements": [{"id": f"shape_{i}", "kind": "shape", "metadata": {"role": "panel_border"}}
                          for i in range(4)]}
    result = compute_repair_score(before, after)
    assert result["improved"] is True
    assert result["repair_score"] > 0.6


# ============================================================================
# Repair agent mock
# ============================================================================


def test_repair_agent_uses_mock_critic_in_tests(tmp_path: Path):
    from photo2slide.phase6.ir_repair_agent import run_repair_agent
    from PIL import Image

    target = tmp_path / "target.jpg"
    Image.new("RGB", (100, 100)).save(target)

    si = {"elements": [{"id": f"shape_{i}", "kind": "shape", "shape_type": "rect",
                        "metadata": {"role": "panel_border"}, "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}}
                       for i in range(8)]}
    si_path = tmp_path / "enhanced_si.json"
    si_path.write_text(json.dumps(si))

    out = tmp_path / "output"
    out.mkdir()
    (out / "debug").mkdir()

    summary = run_repair_agent(
        str(target), str(si_path), str(out),
        backend="mock", max_iter=2, run_id="test",
    )
    assert summary["agent_ran"] is True
    assert summary["iterations"] >= 1
