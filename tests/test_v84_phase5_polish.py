"""Tests for v8.4: selected_pptx, enable-phase5a, z_order, no_box_reason, force_panel_border."""

import json
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image


# ============================================================================
# selected_pptx
# ============================================================================


def test_phase5a_batch_writes_selected_pptx_when_phase5_ok(tmp_path: Path, monkeypatch):
    """When Phase5 succeeds, selected_pptx copies from phase5_pptx."""
    from photo2slide.cli.run_phase5a_vlm_batch import _finalize_selected_pptx
    out_root = tmp_path / "outputs"
    rid = "test"
    run_dir = out_root / rid
    run_dir.mkdir(parents=True)

    # Create both PPTX files
    (run_dir / "test_phase5a_vlm.pptx").write_text("phase5-content")
    (run_dir / "test_v1.pptx").write_text("baseline-content")

    row = {"run_id": rid, "ok": True}
    _finalize_selected_pptx(row, out_root, rid)

    assert row["selected_source"] == "phase5"
    assert row["selected_reason"] == "phase5_render_ok"
    assert (run_dir / "test_selected.pptx").exists()
    assert (run_dir / "test_selected.pptx").read_text() == "phase5-content"


def test_phase5a_batch_selected_fallbacks_to_baseline_when_phase5_fails(tmp_path: Path):
    from photo2slide.cli.run_phase5a_vlm_batch import _finalize_selected_pptx
    out_root = tmp_path / "outputs"
    rid = "test"
    run_dir = out_root / rid
    run_dir.mkdir(parents=True)

    # Only baseline exists, Phase5 failed
    (run_dir / "test_v1.pptx").write_text("baseline-content")

    row = {"run_id": rid, "ok": False}
    _finalize_selected_pptx(row, out_root, rid)

    assert row["selected_source"] == "baseline_fallback"
    assert (run_dir / "test_selected.pptx").exists()
    assert (run_dir / "test_selected.pptx").read_text() == "baseline-content"


def test_phase5a_batch_report_contains_selected_pptx(tmp_path: Path):
    from photo2slide.cli.run_phase5a_vlm_batch import _finalize_selected_pptx
    out_root = tmp_path / "outputs"
    rid = "test"
    run_dir = out_root / rid
    run_dir.mkdir(parents=True)
    (run_dir / "test_v1.pptx").write_text("content")

    row = {"run_id": rid, "ok": False}
    _finalize_selected_pptx(row, out_root, rid)

    assert "baseline_pptx" in row
    assert "phase5_pptx" in row
    assert "selected_pptx" in row
    assert "selected_source" in row
    assert "selected_reason" in row


# ============================================================================
# run_batch --enable-phase5a
# ============================================================================


def test_run_batch_has_enable_phase5a_param():
    """run_batch parser includes --enable-phase5a."""
    from photo2slide.cli.run_batch import build_parser
    p = build_parser()
    args = p.parse_args(["--input-dir", "/tmp"])
    assert args.enable_phase5a == "false"


def test_run_batch_enable_phase5a_true():
    from photo2slide.cli.run_batch import build_parser
    p = build_parser()
    args = p.parse_args([
        "--input-dir", "/tmp",
        "--enable-phase5a", "true",
        "--phase5-backend", "mock",
    ])
    assert args.enable_phase5a == "true"
    assert args.phase5_backend == "mock"


# ============================================================================
# z_order
# ============================================================================


def test_panel_border_z_order_above_image_default():
    """panel_border z_order (80) > image default (50)."""
    from photo2slide.phase5.vlm_visual_primitive_validator import _normalize_z_order
    z = _normalize_z_order("panel_border", "rect", 1)
    assert z == 80


def test_divider_z_order_above_image_default():
    from photo2slide.phase5.vlm_visual_primitive_validator import _normalize_z_order
    z = _normalize_z_order("divider", "line", 5)
    assert z == 85


def test_background_z_order_below_image():
    from photo2slide.phase5.vlm_visual_primitive_validator import _normalize_z_order
    z = _normalize_z_order("background_block", "rect", 0)
    assert z == 0


def test_number_marker_above_panel():
    from photo2slide.phase5.vlm_visual_primitive_validator import _normalize_z_order
    z = _normalize_z_order("number_marker", "ellipse", 10)
    assert z == 90


def test_apply_visual_primitives_normalizes_role_z_order():
    """merge function assigns default z_order to image=50, text=100."""
    from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir

    slide_ir = {
        "slide": {"width": 13.333, "height": 7.5},
        "elements": [
            {"id": "el_img_1", "kind": "image",
             "source_region_id": "r1",
             "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}},
            {"id": "el_text_1", "kind": "text",
             "source_region_id": "r2",
             "bbox": {"x": 0, "y": 0, "w": 1, "h": 1}, "text": "hi"},
        ],
    }
    vp = {"primitives": []}
    enriched, report = merge_visual_primitives_into_slide_ir(slide_ir, vp)

    # Check z_order defaults
    img_el = [e for e in enriched["elements"] if e["kind"] == "image"][0]
    txt_el = [e for e in enriched["elements"] if e["kind"] == "text"][0]
    assert img_el["z_order"] == 50
    assert txt_el["z_order"] == 100
    assert report["z_order_normalized"] is True


# ============================================================================
# no_box_reason
# ============================================================================


def test_phase5_report_no_box_reason_vlm_did_not_propose(tmp_path: Path):
    """When VLM proposes 0 primitives → no_box_reason."""
    from photo2slide.cli.run_phase5a_vlm_batch import _compute_no_box_reason

    row = {
        "run_id": "test", "raw_primitive_count": 0, "kept_primitive_count": 0,
        "api_call_ok": True, "parse_ok": True, "render_ok": True,
        "raw_json_exists": False, "visual_ir_exists": False,
        "enhanced_slide_ir_exists": False, "render_report_exists": False,
    }
    _compute_no_box_reason(row, tmp_path, "test")

    assert row["panel_border_raw_count"] == 0
    assert row["panel_border_rendered_count"] == 0
    assert row["no_box_reason"] == "vlm_did_not_propose"


def test_phase5_report_no_box_reason_validator_dropped(tmp_path: Path):
    """VLM proposed panel_border but validator dropped it."""
    from photo2slide.cli.run_phase5a_vlm_batch import _compute_no_box_reason

    debug = tmp_path / "test" / "debug"
    debug.mkdir(parents=True)
    (debug / "08_visual_primitives_vlm_raw.json").write_text(json.dumps({
        "primitives": [{"id": "r1", "primitive_type": "rect", "role": "panel_border",
                        "bbox_px": [10, 10, 100, 100], "confidence": 0.8}]
    }))
    (debug / "08_visual_primitives.json").write_text(json.dumps({"primitives": []}))

    row = {
        "run_id": "test", "raw_primitive_count": 1, "kept_primitive_count": 0,
        "api_call_ok": True, "render_ok": True,
    }
    _compute_no_box_reason(row, tmp_path, "test")

    assert row["panel_border_raw_count"] == 1
    assert row["panel_border_kept_count"] == 0
    assert row["no_box_reason"] == "validator_dropped"


def test_phase5_report_panel_border_counts_when_rendered(tmp_path: Path):
    from photo2slide.cli.run_phase5a_vlm_batch import _compute_no_box_reason

    debug = tmp_path / "test" / "debug"
    debug.mkdir(parents=True)
    phase5_dir = tmp_path / "test" / "debug_phase5a_vlm"
    phase5_dir.mkdir(parents=True)

    (debug / "08_visual_primitives_vlm_raw.json").write_text(json.dumps({
        "primitives": [{"id": "r1", "primitive_type": "rect", "role": "panel_border",
                        "bbox_px": [10, 10, 100, 100], "confidence": 0.8}]
    }))
    (debug / "08_visual_primitives.json").write_text(json.dumps({
        "primitives": [{"id": "vp_1", "primitive_type": "rect", "role": "panel_border",
                        "bbox": {"x": 0, "y": 0, "w": 1, "h": 1},
                        "style": {}, "z_order": 80, "confidence": 0.8}]
    }))
    (debug / "08_enhanced_slide_ir.json").write_text(json.dumps({
        "elements": [{"id": "shape_1", "kind": "shape", "shape_type": "rect",
                      "metadata": {"role": "panel_border"}}]
    }))
    (phase5_dir / "06_render_report.json").write_text(json.dumps({
        "ok": True, "rendered_shape_count": 1, "failed_shape_count": 0, "elements": [],
    }))

    row = {"run_id": "test", "api_call_ok": True, "render_ok": True}
    _compute_no_box_reason(row, tmp_path, "test")

    assert row["panel_border_raw_count"] == 1
    assert row["panel_border_kept_count"] == 1
    assert row["panel_border_applied_count"] == 1
    assert row["panel_border_rendered_count"] == 1
    assert row["no_box_reason"] is None


# ============================================================================
# force_panel_border
# ============================================================================


def test_force_panel_border_disabled_by_default():
    from photo2slide.cli.run_phase5a_vlm_batch import build_parser, _bool_arg
    p = build_parser()
    args = p.parse_args(["--input-dir", "/tmp"])
    assert _bool_arg(args.phase5_force_panel_border) is False


def test_force_panel_border_enabled_by_flag():
    from photo2slide.cli.run_phase5a_vlm_batch import build_parser, _bool_arg
    p = build_parser()
    args = p.parse_args(["--input-dir", "/tmp", "--phase5-force-panel-border", "true"])
    assert _bool_arg(args.phase5_force_panel_border) is True


def test_force_panel_border_generates_when_no_panel_border(tmp_path: Path):
    from photo2slide.cli.run_phase5a_vlm_batch import _apply_force_panel_border
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)

    # No panel_border in visual ir
    (debug / "08_visual_primitives.json").write_text(json.dumps({"primitives": [
        {"id": "vp_1", "primitive_type": "rect", "role": "divider",
         "bbox": {"x": 1, "y": 1, "w": 1, "h": 0.01}, "style": {},
         "z_order": 85, "confidence": 0.8},
    ]}))
    # Multiple substantial text elements + an image → clusters that pass scoring
    (debug / "05_slide_ir.json").write_text(json.dumps({
        "slide": {"width": 13.333, "height": 7.5},
        "elements": [
            {"id": "el_1", "kind": "image", "bbox": {"x": 2, "y": 1, "w": 4, "h": 3},
             "source_region_id": "r1"},
            {"id": "el_2", "kind": "text", "text": "Title Here",
             "bbox": {"x": 2, "y": 4.2, "w": 4, "h": 0.5}, "source_region_id": "r2"},
            {"id": "el_3", "kind": "text", "text": "Body paragraph text",
             "bbox": {"x": 2, "y": 4.9, "w": 4, "h": 1.5}, "source_region_id": "r3"},
        ],
    }))

    _apply_force_panel_border(rid, out_root, debug)

    vp = json.loads((debug / "08_visual_primitives.json").read_text())
    borders = [p for p in vp["primitives"] if p.get("role") == "panel_border"]
    # v8.6: only clusters above scoring threshold get borders
    assert len(borders) >= 1
    assert borders[0]["source"] == "deterministic_panel_cluster"
    assert borders[0]["confidence"] == 1.0


def test_force_panel_border_generates_from_text_cluster(tmp_path: Path):
    """v8.6: multi-text clusters still get borders; single-text filtered out."""
    from photo2slide.cli.run_phase5a_vlm_batch import _apply_force_panel_border
    out_root = tmp_path / "outputs"
    rid = "test"
    debug = out_root / rid / "debug"
    debug.mkdir(parents=True)

    (debug / "08_visual_primitives.json").write_text(json.dumps({"primitives": []}))
    # Multiple text elements in same area (should form a cluster that scores > threshold)
    (debug / "05_slide_ir.json").write_text(json.dumps({
        "slide": {"width": 13.333, "height": 7.5},
        "elements": [
            {"id": "el_1", "kind": "text", "text": "Title Here",
             "bbox": {"x": 1, "y": 0.5, "w": 5, "h": 0.5}, "source_region_id": "r1"},
            {"id": "el_2", "kind": "text", "text": "Body text content goes here",
             "bbox": {"x": 1, "y": 1.2, "w": 5, "h": 2.0}, "source_region_id": "r2"},
        ],
    }))

    _apply_force_panel_border(rid, out_root, debug)

    vp = json.loads((debug / "08_visual_primitives.json").read_text())
    borders = [p for p in vp["primitives"] if p.get("role") == "panel_border"]
    # multi-text cluster scores above threshold → gets border
    assert len(borders) >= 1
    assert borders[0]["source"] == "deterministic_panel_cluster"


# ============================================================================
# full_slide report clarity
# ============================================================================


def test_crop_info_full_slide_has_mineru_page_size(tmp_path: Path):
    from photo2slide.cli.prepare_slide_ir import main

    manifest_dir = tmp_path / "mineru" / "test"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "manifest.json").write_text(json.dumps({
        "ok": True, "input": {"path": "input/t.jpeg", "file_name": "t.jpeg"},
    }))
    img_dir = manifest_dir / "input"
    img_dir.mkdir(parents=True)
    Image.new("RGB", (100, 100)).save(img_dir / "t.jpeg")

    regions = [{"id": "r1", "bbox_px": [10, 10, 50, 50],
                "metadata": {"page_size": [100.0, 100.0], "render_candidate": True},
                "text": "t", "phase2": {"filter_action": "keep"},
                "region_type": "text", "source_type": "text"}]
    reg_path = tmp_path / "regions.json"
    reg_path.write_text(json.dumps(regions))
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    main(["--manifest", str(manifest_dir / "manifest.json"),
          "--regions", str(reg_path), "--output-dir", str(out_dir),
          "--coordinate-mode", "full_slide"])

    crop_info = json.loads((out_dir / "03_crop_info.json").read_text())
    assert crop_info["coordinate_mode"] == "full_slide"
    assert "mineru_page_bbox" in crop_info
    assert "mineru_page_size" in crop_info
    assert crop_info["crop_bbox_source"] == "full_slide_mineru_page_bbox"
    assert "note" in crop_info
