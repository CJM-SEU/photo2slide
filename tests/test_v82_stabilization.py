"""Tests for v8.2 stabilization fixes.

No real API calls.
"""

import json
from pathlib import Path
from unittest import mock

import numpy as np
import pytest
from PIL import Image

from photo2slide.phase0.slide_boundary_validator import validate_slide_boundary


# ============================================================================
# P0-1: Phase5 manifest
# ============================================================================


def test_phase5a_batch_passes_manifest_to_render_pptx(tmp_path: Path):
    """When manifest exists, it is passed to render_pptx."""
    from photo2slide.cli.run_phase5a_vlm_batch import _run_step
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)
    # Setup prerequisites
    (debug / "05_slide_ir.json").write_text(
        json.dumps({"slide": {"width": 13.33, "height": 7.5}, "elements": []}))
    (debug / "08_enhanced_slide_ir.json").write_text(
        json.dumps({"slide": {"width": 13.33, "height": 7.5}, "elements": []}))
    (debug / "08_visual_primitives.json").write_text(
        json.dumps({"primitives": []}))
    # Create manifest
    manifest_dir = out_root / rid / "mineru" / rid
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "manifest.json").write_text(json.dumps({"ok": True}))
    # Input image
    input_dir = tmp_path / "Raw_photos"
    input_dir.mkdir()
    Image.new("RGB", (100, 100)).save(input_dir / f"{rid}.jpeg")

    args = mock.MagicMock()
    args.input_dir = str(input_dir)
    args.render_back = "false"
    args.backend = "mock"
    args.verbose = False
    args.provider = None
    args.model = None
    args.temperature = None
    args.clean_phase5a_artifacts = False

    with mock.patch("subprocess.run") as mock_run:
        mock_result = mock.MagicMock()
        mock_result.returncode = 0
        mock_run.return_value = mock_result

        _run_step("render_pptx", rid, out_root, debug, args)

        # Check --manifest was in the command
        call_args = mock_run.call_args[0][0]
        cmd_str = " ".join(str(a) for a in call_args)
        assert "--manifest" in cmd_str
        assert "manifest.json" in cmd_str


def test_phase5a_batch_reports_manifest_missing(tmp_path: Path):
    """When manifest doesn't exist, batch reports it."""
    from photo2slide.cli.run_phase5a_vlm_batch import _collect_row
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)
    debug_phase5 = out_root / rid / "debug_phase5a_vlm"
    debug_phase5.mkdir(parents=True)

    row = _collect_row(rid, out_root, debug, debug_phase5, render_back=False,
                       render_back_required=False)
    assert row["manifest_exists"] is False
    assert row["manifest_passed_to_renderer"] is False
    assert "manifest_path" in row


# ============================================================================
# P0-2: missing_asset regression
# ============================================================================


def test_phase5a_batch_fails_on_missing_asset_regression(tmp_path: Path):
    """When Phase5 has more missing assets than baseline → regression detected."""
    from photo2slide.cli.run_phase5a_vlm_batch import _check_asset_regression
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)

    # Baseline: 0 missing
    (debug / "06_render_report.json").write_text(
        json.dumps({"ok": True, "missing_asset_count": 0}))

    row = {"run_id": rid, "missing_asset_count": 3}
    _check_asset_regression(row, out_root, rid)
    assert row["missing_asset_regression"] is True
    assert row["baseline_missing_asset_count"] == 0


def test_phase5a_batch_no_regression_when_equal(tmp_path: Path):
    from photo2slide.cli.run_phase5a_vlm_batch import _check_asset_regression
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)
    (debug / "06_render_report.json").write_text(
        json.dumps({"ok": True, "missing_asset_count": 2}))

    row = {"run_id": rid, "missing_asset_count": 2}
    _check_asset_regression(row, out_root, rid)
    assert row["missing_asset_regression"] is False


# ============================================================================
# P0-3: preprocess rejects unimplemented backends
# ============================================================================


def test_preprocess_rejects_unimplemented_cv_backend(tmp_path: Path):
    """--backend cv should fail with argparse error."""
    from photo2slide.cli.preprocess_origin_photos import build_parser
    p = build_parser()
    with pytest.raises(SystemExit):
        p.parse_args(["--backend", "cv"])


def test_preprocess_rejects_unimplemented_cv_vlm_backend(tmp_path: Path):
    from photo2slide.cli.preprocess_origin_photos import build_parser
    p = build_parser()
    with pytest.raises(SystemExit):
        p.parse_args(["--backend", "cv-vlm"])


def test_preprocess_fallback_not_available(tmp_path: Path):
    """--fallback is no longer an accepted argument."""
    from photo2slide.cli.preprocess_origin_photos import build_parser
    p = build_parser()
    with pytest.raises(SystemExit):
        p.parse_args(["--fallback", "full_image_resize"])


# ============================================================================
# P1-1: visual_qa_ok semantics
# ============================================================================


def test_phase5a_batch_visual_qa_false_when_render_back_failed(tmp_path: Path):
    """When render_back fails, visual_qa_ok=False but run can still be ok."""
    from photo2slide.cli.run_phase5a_vlm_batch import _collect_row
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)
    debug_phase5 = out_root / rid / "debug_phase5a_vlm"
    debug_phase5.mkdir(parents=True)

    # Write render report with render_back failed
    (debug_phase5 / "06_render_report.json").write_text(json.dumps({
        "ok": True, "missing_asset_count": 0,
        "render_back": {"ok": False, "error": "soffice not found"},
        "output_pptx": "test.pptx",
    }))

    row = _collect_row(rid, out_root, debug, debug_phase5,
                       render_back=True, render_back_required=False)
    assert row["render_back_ok"] is False
    assert row["render_back_status"] == "failed"
    assert row["visual_qa_ok"] is False
    assert row["render_ok"] is True  # PPTX ok


def test_phase5a_batch_render_back_required_fails_run(tmp_path: Path):
    """When render_back_required=true and render_back fails → row.ok=False."""
    from photo2slide.cli.run_phase5a_vlm_batch import _collect_row
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)
    debug_phase5 = out_root / rid / "debug_phase5a_vlm"
    debug_phase5.mkdir(parents=True)

    (debug_phase5 / "06_render_report.json").write_text(json.dumps({
        "ok": True, "missing_asset_count": 0,
        "render_back": {"ok": False},
        "output_pptx": "test.pptx",
    }))

    row = _collect_row(rid, out_root, debug, debug_phase5,
                       render_back=True, render_back_required=True)
    assert row["render_back_ok"] is False
    assert row["render_back_required"] is True


# ============================================================================
# P1-2: validator report semantics
# ============================================================================


def test_validator_ok_true_when_some_primitives_dropped_safely():
    from photo2slide.phase5.vlm_visual_primitive_validator import (
        validate_and_convert_vlm_proposal_to_visual_ir,
    )
    raw = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "good", "primitive_type": "rect", "role": "panel_border",
             "bbox_px": [50, 50, 500, 300],
             "style": {}, "confidence": 0.8},
            {"id": "low", "primitive_type": "rect", "role": "divider",
             "bbox_px": [50, 50, 500, 300],
             "style": {}, "confidence": 0.2},  # below min_confidence
        ],
    }
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["system_ok"] is True
    assert report["visual_ir_ok"] is True
    assert report["ok"] is True  # dropping one is normal
    assert report["all_primitives_kept"] is False
    assert report["kept_primitive_count"] == 1
    assert report["low_confidence_drop_count"] == 1


def test_validator_all_primitives_kept_false_when_dropped():
    from photo2slide.phase5.vlm_visual_primitive_validator import (
        validate_and_convert_vlm_proposal_to_visual_ir,
    )
    raw = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "bad", "primitive_type": "weird_shape", "role": "panel_border",
             "bbox_px": [50, 50, 500, 300],
             "style": {}, "confidence": 0.8},
        ],
    }
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["all_primitives_kept"] is False
    assert report["unsupported_primitive_count"] == 1


def test_validator_system_ok_false_on_schema_error():
    from photo2slide.phase5.vlm_visual_primitive_validator import (
        validate_and_convert_vlm_proposal_to_visual_ir,
    )
    raw = {
        "schema_version": "completely_unknown_v99",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [],
    }
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["system_ok"] is False
    assert report["visual_ir_ok"] is False
    assert report["ok"] is False


# ============================================================================
# P1-3: background gate
# ============================================================================


def test_validator_drops_large_panel_background():
    from photo2slide.phase5.vlm_visual_primitive_validator import (
        validate_and_convert_vlm_proposal_to_visual_ir,
    )
    # Full-slide background → should be dropped (area > 35%)
    raw = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "bg", "primitive_type": "rect", "role": "panel_background",
             "bbox_px": [0, 0, 1280, 720],
             "style": {"fill_color": "#FFFFFF"}, "confidence": 0.8},
        ],
    }
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["background_area_drop_count"] == 1
    assert report["kept_primitive_count"] == 0


def test_validator_keeps_small_panel_background():
    from photo2slide.phase5.vlm_visual_primitive_validator import (
        validate_and_convert_vlm_proposal_to_visual_ir,
    )
    # Small panel (< 35% area) → kept
    raw = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "bg", "primitive_type": "rect", "role": "panel_background",
             "bbox_px": [100, 100, 500, 300],  # 400x200 = 80000 / 921600 ≈ 8.7%
             "style": {"fill_color": "#FFF8E1"}, "confidence": 0.8},
        ],
    }
    _, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["kept_primitive_count"] == 1


def test_validator_clamps_background_opacity():
    from photo2slide.phase5.vlm_visual_primitive_validator import (
        validate_and_convert_vlm_proposal_to_visual_ir,
    )
    raw = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "bg", "primitive_type": "rect", "role": "panel_background",
             "bbox_px": [100, 100, 500, 300],
             "style": {"fill_color": "#FFF8E1", "opacity": 0.9},
             "confidence": 0.8},
        ],
    }
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["background_opacity_clamped_count"] == 1
    assert vp_ir["primitives"][0]["style"]["opacity"] == 0.35


# ============================================================================
# P1-4: SlideIR summary in prompt
# ============================================================================


def test_visual_primitive_prompt_contains_forbidden_regions():
    from photo2slide.cli.propose_visual_primitives_vlm import _build_propose_prompt
    summary = [
        {"element_id": "el_1", "kind": "text", "text": "Hello"},
        {"element_id": "el_2", "kind": "image", "asset_type": "image_asset",
         "bbox_px": {"x": 600, "y": 150, "w": 500, "h": 350},
         "is_forbidden_region": True},
    ]
    prompt = _build_propose_prompt(summary)
    assert "Forbidden regions" in prompt
    assert "el_2" in prompt
    assert "image_asset" in prompt


def test_slide_ir_summary_truncates_text():
    from photo2slide.phase5.slide_ir_summarizer import summarise_slide_ir_for_vlm
    si = {"elements": [
        {"id": "t1", "kind": "text", "text": "A" * 200,
         "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}}
    ]}
    s = summarise_slide_ir_for_vlm(si, max_text_len=80)
    assert len(s[0]["text"]) == 80


def test_slide_ir_summary_excludes_asset_abs_path():
    from photo2slide.phase5.slide_ir_summarizer import summarise_slide_ir_for_vlm
    si = {"elements": [
        {"id": "img", "kind": "image", "asset_abs_path": "/secret/path/img.jpg",
         "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}}
    ]}
    s = summarise_slide_ir_for_vlm(si)
    assert "asset_abs_path" not in s[0]
    assert "/secret" not in json.dumps(s)


# ============================================================================
# P2-1: boundary validator geometry metrics
# ============================================================================


def test_boundary_validator_reports_area_ratio():
    result = validate_slide_boundary({
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": {
            "top_left": [80, 50], "top_right": [930, 55],
            "bottom_right": [940, 700], "bottom_left": [75, 695],
        },
        "confidence": 0.92,
    }, (1024, 768))
    assert result["area_ratio"] is not None
    assert result["area_ratio"] > 0.5  # should occupy ~65%+ of image


def test_boundary_validator_rejects_too_small_boundary():
    # Very small quad (< 15% area) → rejected
    result = validate_slide_boundary({
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": {
            "top_left": [100, 100], "top_right": [200, 100],
            "bottom_right": [200, 200], "bottom_left": [100, 200],
        },
        "confidence": 0.9,
    }, (1024, 768))
    assert result["boundary_ok"] is False
    assert any("area_too_small" in e for e in result["errors"])


def test_boundary_validator_reports_aspect_ratio():
    result = validate_slide_boundary({
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": {
            "top_left": [80, 50], "top_right": [930, 55],
            "bottom_right": [940, 700], "bottom_left": [75, 695],
        },
        "confidence": 0.92,
    }, (1024, 768))
    assert result.get("aspect_ratio_before_warp") is not None
    assert 1.0 < result["aspect_ratio_before_warp"] < 2.5  # ~16:9-ish
    assert result.get("edge_margin") is not None
    assert result.get("boundary_touches_image_edge") is False


# ============================================================================
# P2-2: preprocess report on failure
# ============================================================================


def test_preprocess_writes_report_on_failure(tmp_path: Path):
    """Failed boundary detection should still write 04_preprocess_report.json."""
    from photo2slide.cli.preprocess_origin_photos import _write_preprocess_report
    debug = tmp_path / "test_debug"
    debug.mkdir(parents=True)

    result = {
        "ok": False, "run_id": "fail", "input_image": "origin/fail.jpg",
        "output_image": None, "boundary_ok": False,
        "error_type": "boundary_validation_failed",
        "error_message": "low confidence",
        "fallback_used": False, "status": "failed",
    }
    _write_preprocess_report(result, debug / "04_preprocess_report.json")
    assert (debug / "04_preprocess_report.json").exists()
    rpt = json.loads((debug / "04_preprocess_report.json").read_text())
    assert rpt["ok"] is False
    assert rpt["error_type"] == "boundary_validation_failed"


def test_preprocess_writes_report_on_skipped_existing(tmp_path: Path):
    from photo2slide.cli.preprocess_origin_photos import _write_preprocess_report
    debug = tmp_path / "test_debug"
    debug.mkdir(parents=True)

    result = {
        "ok": True, "run_id": "skip", "input_image": "origin/skip.jpg",
        "output_image": "Raw/skip.jpeg", "status": "skipped_existing",
        "boundary_ok": None, "fallback_used": False,
    }
    _write_preprocess_report(result, debug / "04_preprocess_report.json")
    assert (debug / "04_preprocess_report.json").exists()
    rpt = json.loads((debug / "04_preprocess_report.json").read_text())
    assert rpt["status"] == "skipped_existing"
    assert rpt["ok"] is True
