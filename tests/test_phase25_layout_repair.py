"""Tests for Phase 2.5: LayoutIR Repair Agent."""

import json
from pathlib import Path

import pytest
from PIL import Image


# ============================================================================
# Layout patch schema
# ============================================================================


def test_layout_patch_schema_accepts_translate_elements():
    from photo2slide.phase25.layout_patch_schema import validate_patch
    patch = {
        "schema_version": "layout_ir_repair_patch_v1",
        "run_id": "t", "diagnosis": {}, "expected_effect": {},
        "operations": [{"op": "translate_elements", "target_ids": ["el_1"],
                        "dx": 0.05, "dy": -0.03, "reason": "shift group"}],
    }
    valid, err = validate_patch(patch)
    assert valid is True


def test_layout_patch_schema_accepts_resize_bbox():
    from photo2slide.phase25.layout_patch_schema import validate_patch
    patch = {
        "schema_version": "layout_ir_repair_patch_v1",
        "run_id": "t", "diagnosis": {}, "expected_effect": {},
        "operations": [{"op": "resize_element_bbox", "target_id": "el_1",
                        "bbox": {"x": 1, "y": 1, "w": 3, "h": 2}, "reason": "resize"}],
    }
    valid, _ = validate_patch(patch)
    assert valid is True


def test_layout_patch_schema_rejects_modify_text():
    from photo2slide.phase25.layout_patch_schema import validate_patch
    patch = {
        "schema_version": "layout_ir_repair_patch_v1",
        "run_id": "t", "diagnosis": {}, "expected_effect": {},
        "operations": [{"op": "translate_element", "target_id": "el_1",
                        "dx": 0.1, "dy": 0.1, "reason": "modify_text content"}],
    }
    valid, err = validate_patch(patch)
    assert valid is False
    assert "forbidden" in err


def test_layout_patch_schema_rejects_unknown_op():
    from photo2slide.phase25.layout_patch_schema import validate_patch
    patch = {
        "schema_version": "layout_ir_repair_patch_v1",
        "run_id": "t", "diagnosis": {}, "expected_effect": {},
        "operations": [{"op": "create_shape", "target_id": "x", "reason": "test"}],
    }
    valid, _ = validate_patch(patch)
    assert valid is False


def test_layout_patch_schema_rejects_create_shape():
    """Phase25 must not create shapes — that's Phase5's job."""
    from photo2slide.phase25.layout_patch_schema import validate_patch
    patch = {
        "schema_version": "layout_ir_repair_patch_v1",
        "run_id": "t", "diagnosis": {}, "expected_effect": {},
        "operations": [{"op": "create_shape", "target_id": "x", "reason": "test"}],
    }
    valid, _ = validate_patch(patch)
    assert valid is False


def test_layout_patch_schema_rejects_too_many_ops():
    from photo2slide.phase25.layout_patch_schema import validate_patch
    ops = [{"op": "translate_element", "target_id": f"el_{i}", "dx": 0.01, "dy": 0.01, "reason": "test"}
           for i in range(15)]
    patch = {"schema_version": "layout_ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {}, "operations": ops}
    valid, _ = validate_patch(patch)
    assert valid is False


# ============================================================================
# Apply layout patch
# ============================================================================


_SAMPLE_SI = {
    "slide": {"width": 13.333333, "height": 7.5},
    "elements": [
        {"id": "el_1", "kind": "text", "text": "Hello",
         "bbox": {"x": 1.0, "y": 0.8, "w": 4.0, "h": 0.5}, "source_region_id": "r1"},
        {"id": "el_2", "kind": "image", "asset_path": "img.jpg",
         "bbox": {"x": 6.0, "y": 2.0, "w": 4.0, "h": 3.0}, "source_region_id": "r2"},
        {"id": "el_3", "kind": "text", "text": "World",
         "bbox": {"x": 1.0, "y": 5.0, "w": 3.0, "h": 0.5}, "source_region_id": "r3"},
    ],
}


def test_apply_layout_patch_translate_elements():
    from photo2slide.phase25.apply_layout_patch import apply_patch
    patch = {"schema_version": "layout_ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {},
             "operations": [{"op": "translate_elements", "target_ids": ["el_1", "el_3"],
                             "dx": 0.1, "dy": -0.05, "reason": "shift group"}]}
    si, report = apply_patch(_SAMPLE_SI, patch)
    assert report["operations_applied"] == 1
    assert si["elements"][0]["bbox"]["x"] == pytest.approx(1.1, abs=0.01)
    assert si["elements"][2]["bbox"]["y"] == pytest.approx(4.95, abs=0.01)


def test_apply_layout_patch_resize_bbox():
    from photo2slide.phase25.apply_layout_patch import apply_patch
    patch = {"schema_version": "layout_ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {},
             "operations": [{"op": "resize_element_bbox", "target_id": "el_2",
                             "bbox": {"x": 6.5, "y": 2.2, "w": 3.5, "h": 2.8}, "reason": "resize"}]}
    si, _ = apply_patch(_SAMPLE_SI, patch)
    assert si["elements"][1]["bbox"]["x"] == 6.5
    assert si["elements"][1]["bbox"]["w"] == 3.5


def test_apply_layout_patch_global_transform():
    from photo2slide.phase25.apply_layout_patch import apply_patch
    patch = {"schema_version": "layout_ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {},
             "operations": [{"op": "apply_global_transform",
                             "target_kinds": ["text", "image"],
                             "dx": -0.1, "dy": 0.05, "scale_x": 1.0, "scale_y": 1.0,
                             "anchor": "slide_center", "reason": "global shift"}]}
    si, _ = apply_patch(_SAMPLE_SI, patch)
    assert si["elements"][0]["bbox"]["x"] == pytest.approx(0.9, abs=0.01)


def test_apply_layout_patch_preserves_text_content():
    from photo2slide.phase25.apply_layout_patch import apply_patch
    patch = {"schema_version": "layout_ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {},
             "operations": [{"op": "translate_element", "target_id": "el_1",
                             "dx": 0.1, "dy": 0.1, "reason": "shift"}]}
    si, _ = apply_patch(_SAMPLE_SI, patch)
    assert si["elements"][0]["text"] == "Hello"


def test_apply_layout_patch_preserves_asset_path():
    from photo2slide.phase25.apply_layout_patch import apply_patch
    patch = {"schema_version": "layout_ir_repair_patch_v1", "run_id": "t",
             "diagnosis": {}, "expected_effect": {},
             "operations": [{"op": "resize_element_bbox", "target_id": "el_2",
                             "bbox": {"x": 6, "y": 2, "w": 3, "h": 2}, "reason": "resize"}]}
    si, _ = apply_patch(_SAMPLE_SI, patch)
    assert si["elements"][1]["asset_path"] == "img.jpg"


# ============================================================================
# Layout audit
# ============================================================================


def test_layout_audit_detects_out_of_bounds():
    from photo2slide.phase25.layout_audit import audit_layout
    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "el_1", "kind": "text", "text": "x",
         "bbox": {"x": -1, "y": -1, "w": 2, "h": 2}}]}
    result = audit_layout(si)
    assert result["out_of_bounds_count"] > 0
    assert result["layout_audit_ok"] is False


def test_layout_audit_detects_overlap_risk():
    from photo2slide.phase25.layout_audit import audit_layout
    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "t1", "kind": "text", "text": "hi",
         "bbox": {"x": 2, "y": 2, "w": 5, "h": 3}},
        {"id": "img1", "kind": "image",
         "bbox": {"x": 3, "y": 3, "w": 5, "h": 3}},
    ]}
    result = audit_layout(si)
    assert result["overlap_risk_count"] > 0


def test_layout_audit_ok_on_clean_si():
    from photo2slide.phase25.layout_audit import audit_layout
    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "t1", "kind": "text", "text": "hi",
         "bbox": {"x": 1, "y": 1, "w": 4, "h": 1}},
        {"id": "img1", "kind": "image",
         "bbox": {"x": 6, "y": 2, "w": 4, "h": 3}},
    ]}
    result = audit_layout(si)
    assert result["layout_audit_ok"] is True


# ============================================================================
# Repair scoring
# ============================================================================


def test_repair_scoring_quality_gate_passes_on_clean():
    from photo2slide.phase25.layout_repair_scoring import compute_repair_score
    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "t1", "kind": "text", "text": "hi",
         "bbox": {"x": 1, "y": 1, "w": 4, "h": 1}},
    ]}
    scoring = compute_repair_score(si)
    assert scoring["quality_gate_passed"] is True
    assert scoring["layout_repair_score"] > 0.78


# ============================================================================
# Repair agent
# ============================================================================


def test_layout_repair_agent_accepts_empty_patch(tmp_path: Path):
    from photo2slide.phase25.layout_repair_agent import run_layout_repair
    target = tmp_path / "target.jpg"
    Image.new("RGB", (100, 100)).save(target)
    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": [
        {"id": "t1", "kind": "text", "text": "hi",
         "bbox": {"x": 1, "y": 1, "w": 4, "h": 1}},
    ]}
    si_path = tmp_path / "si.json"
    si_path.write_text(json.dumps(si))
    out = tmp_path / "out"
    out.mkdir()

    summary = run_layout_repair(str(target), str(si_path), str(out),
                                backend="mock", max_iter=1)
    assert summary["layout_repair_ok"] is True
    assert "iterations" in summary


def test_layout_repair_agent_writes_final_report(tmp_path: Path):
    from photo2slide.phase25.layout_repair_agent import run_layout_repair
    target = tmp_path / "target.jpg"
    Image.new("RGB", (100, 100)).save(target)
    si = {"slide": {"width": 13.333, "height": 7.5}, "elements": []}
    si_path = tmp_path / "si.json"
    si_path.write_text(json.dumps(si))
    out = tmp_path / "out"
    out.mkdir()

    run_layout_repair(str(target), str(si_path), str(out), backend="mock", max_iter=1)
    assert (out / "layout_repair_final_report.json").exists()


# ============================================================================
# run_batch integration
# ============================================================================


def test_run_batch_layout_repair_disabled_by_default():
    from photo2slide.cli.run_batch import build_parser
    p = build_parser()
    args = p.parse_args(["--input-dir", "/tmp"])
    assert args.enable_layout_repair_agent == "false"


def test_run_batch_layout_repair_enabled():
    from photo2slide.cli.run_batch import build_parser
    p = build_parser()
    args = p.parse_args(["--input-dir", "/tmp", "--enable-layout-repair-agent", "true"])
    assert args.enable_layout_repair_agent == "true"


def test_run_pipeline_has_layout_repair_params():
    from photo2slide.cli.run_pipeline import build_parser
    p = build_parser()
    args = p.parse_args(["--input", "/tmp"])
    assert args.enable_layout_repair_agent == "false"
    assert args.layout_repair_max_iter == 3
