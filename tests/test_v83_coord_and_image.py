"""Tests for v8.3: full_slide coordinate mode + contain image fit + aspect audit.

No real API calls.
"""

import json
from pathlib import Path

import pytest
from PIL import Image


# ============================================================================
# Phase2 coordinate modes
# ============================================================================


def test_full_slide_mode_uses_full_page_bbox():
    """In full_slide mode, content_bbox_mineru = [0,0,page_w,page_h]."""
    from photo2slide.preprocess.coord_mapper import map_bbox_to_slide
    page_w, page_h = 368.0, 276.0
    sw, sh = 13.333333, 7.5

    # Full page as content bbox
    content_bbox = [0.0, 0.0, page_w, page_h]

    # A bbox in the center of the page
    bbox_px = [100.0, 50.0, 268.0, 226.0]
    mapped = map_bbox_to_slide(bbox_px, content_bbox, sw, sh, fit_mode="contain")

    # The full page should map centered on the slide with some letterboxing
    # scale = min(13.333/368, 7.5/276) = min(0.03623, 0.02717) = 0.02717
    # Content width = 368 * scale = 10.0, content height = 276 * scale = 7.5
    # offset_x = (13.333 - 10.0) / 2 = 1.6667, offset_y = 0
    # x = 1.6667 + (100 - 0) * scale = 1.6667 + 2.717 = 4.38
    # y = 0 + (50 - 0) * scale = 1.359
    # w = (268-100) * scale = 4.565, h = (226-50) * scale = 4.783

    assert mapped["x"] > 1.6
    assert mapped["y"] > 0
    assert mapped["w"] > 1.0
    assert mapped["h"] > 1.0
    # The full page should map to slide size
    assert abs(mapped["w"] - 4.565) < 0.1
    assert abs(mapped["h"] - 4.783) < 0.1


def test_bbox_mapping_scales_x_y_w_h():
    """Verify that x, y, w, h are all scaled — not just center point."""
    from photo2slide.preprocess.coord_mapper import map_bbox_to_slide
    sw, sh = 13.333333, 7.5

    # Two bboxes with same center but different sizes
    content_bbox = [0.0, 0.0, 368.0, 276.0]
    b1 = [164.0, 113.0, 204.0, 163.0]  # center = (184, 138), w=40, h=50
    b2 = [144.0, 88.0, 224.0, 188.0]   # center = (184, 138), w=80, h=100

    m1 = map_bbox_to_slide(b1, content_bbox, sw, sh)
    m2 = map_bbox_to_slide(b2, content_bbox, sw, sh)

    # Centers should be the same
    c1_x = m1["x"] + m1["w"] / 2
    c1_y = m1["y"] + m1["h"] / 2
    c2_x = m2["x"] + m2["w"] / 2
    c2_y = m2["y"] + m2["h"] / 2
    assert abs(c1_x - c2_x) < 1e-4
    assert abs(c1_y - c2_y) < 1e-4

    # But widths/heights should differ (w2 = 2*w1, h2 = 2*h1)
    assert abs(m2["w"] - 2 * m1["w"]) < 1e-4
    assert abs(m2["h"] - 2 * m1["h"]) < 1e-4


def test_image_bbox_not_center_only_scaled():
    """Image bbox width and height are also scaled."""
    from photo2slide.preprocess.coord_mapper import map_bbox_to_slide
    sw, sh = 13.333333, 7.5

    # A tall narrow image
    content_bbox = [0.0, 0.0, 368.0, 276.0]
    bbox = [250.0, 50.0, 300.0, 200.0]  # w=50, h=150, ar=0.33
    mapped = map_bbox_to_slide(bbox, content_bbox, sw, sh)

    slot_ar = mapped["w"] / mapped["h"]
    # Slot aspect ratio should match bbox aspect ratio
    assert abs(slot_ar - 50.0/150.0) < 1e-3


def test_content_crop_mode_uses_content_bbox():
    """In content_crop mode, bboxes are mapped relative to content area."""
    from photo2slide.preprocess.coord_mapper import map_bbox_to_slide
    sw, sh = 13.333333, 7.5

    # Content is only the right half of the page
    content_bbox = [184.0, 0.0, 368.0, 276.0]
    bbox = [250.0, 50.0, 300.0, 200.0]

    mapped = map_bbox_to_slide(bbox, content_bbox, sw, sh)

    # In content_crop, the content expands to fill the slide (contain)
    # bbox is relative to content origin
    assert mapped["x"] > 1.0  # shifted right by the content expand


# ============================================================================
# CLI: prepare_slide_ir defaults
# ============================================================================


def test_prepare_slide_ir_defaults_full_slide():
    from photo2slide.cli.prepare_slide_ir import build_parser
    p = build_parser()
    args = p.parse_args(["--manifest", "/tmp/test"])
    assert args.coordinate_mode == "full_slide"
    assert args.crop_to_content == "false"


def test_prepare_slide_ir_explicit_content_crop():
    from photo2slide.cli.prepare_slide_ir import build_parser
    p = build_parser()
    args = p.parse_args([
        "--manifest", "/tmp/test",
        "--coordinate-mode", "content_crop",
    ])
    assert args.coordinate_mode == "content_crop"


# ============================================================================
# Image contain fit
# ============================================================================


def test_fit_image_contain_wide_image_in_square_slot():
    from photo2slide.render.pptx_renderer import _fit_image_contain
    # Wide image (16:9) in a square slot
    r = _fit_image_contain(0, 0, 1000000, 1000000, 1600, 900)
    # Should be letterboxed vertically: render_w = slot_w, render_h < slot_h
    assert r[2] == 1000000  # width fills slot
    assert r[3] < 1000000   # height is less than slot
    # Aspect ratio preserved
    assert abs(r[2] / r[3] - 1600.0/900.0) < 0.01


def test_fit_image_contain_tall_image_in_wide_slot():
    from photo2slide.render.pptx_renderer import _fit_image_contain
    # Tall image (portrait 2:3) in a wide slot (16:9)
    r = _fit_image_contain(0, 0, 1600000, 900000, 600, 900)
    # Should be letterboxed horizontally: render_h = slot_h, render_w < slot_w
    assert r[3] == 900000  # height fills slot
    assert r[2] < 1600000  # width is less than slot
    assert abs(r[2] / r[3] - 600.0/900.0) < 0.01


def test_fit_image_contain_same_aspect():
    from photo2slide.render.pptx_renderer import _fit_image_contain
    r = _fit_image_contain(100, 200, 1600, 900, 1600, 900)
    assert r == (100, 200, 1600, 900)


def test_render_image_contain_preserves_asset_aspect_ratio(tmp_path: Path):
    """Integration: rendering an image with contain mode preserves aspect."""
    from photo2slide.render.pptx_renderer import PptxRenderer, PptxRenderConfig

    # Create a tiny test image
    img_path = tmp_path / "test_img.jpg"
    Image.new("RGB", (1600, 900)).save(img_path)

    # Create a slide with a squarish image element (slot ar != image ar)
    slide_ir = {
        "slide": {"width": 13.333333, "height": 7.5, "aspect_ratio": "16:9"},
        "elements": [{
            "id": "el_img_1", "kind": "image",
            "source_region_id": "r_img_1",
            "bbox": {"x": 1.0, "y": 1.0, "w": 4.0, "h": 4.0},  # square slot
            "asset_path": str(img_path),
            "metadata": {},
        }],
        "background": {"type": "solid", "color": "#FFFFFF"},
    }
    si_path = tmp_path / "slide_ir.json"
    si_path.write_text(json.dumps(slide_ir))

    cfg = PptxRenderConfig(
        slide_ir_path=si_path,
        output_path=tmp_path / "out.pptx",
        debug_dir=tmp_path / "debug",
        image_fit_mode="contain",
    )
    renderer = PptxRenderer(cfg)
    report = renderer.run()

    # Check aspect audit
    audit = report["image_aspect_audit"]
    assert audit["image_count"] == 1
    assert audit["image_fit_mode"] == "contain"
    assert audit["distorted_image_count"] == 0

    # Check element-level audit
    img_el = report["elements"][0]
    assert img_el["image_fit_mode"] == "contain"
    assert img_el["aspect_preserved"] is True
    assert img_el["aspect_error_pct"] < 0.5
    # slot is square (4×4), image is 16:9 → rendered height < slot height
    assert img_el["slot_bbox"]["h"] != img_el["rendered_bbox"]["h"]


def test_render_image_stretch_mode_is_explicit(tmp_path: Path):
    from photo2slide.render.pptx_renderer import PptxRenderer, PptxRenderConfig

    img_path = tmp_path / "test_img.jpg"
    Image.new("RGB", (1600, 900)).save(img_path)

    slide_ir = {
        "slide": {"width": 13.333333, "height": 7.5, "aspect_ratio": "16:9"},
        "elements": [{
            "id": "el_img_1", "kind": "image",
            "bbox": {"x": 1.0, "y": 1.0, "w": 4.0, "h": 4.0},
            "asset_path": str(img_path),
            "source_region_id": "r_img_1",
            "metadata": {},
        }],
        "background": {"type": "solid", "color": "#FFFFFF"},
    }
    si_path = tmp_path / "slide_ir.json"
    si_path.write_text(json.dumps(slide_ir))

    cfg = PptxRenderConfig(
        slide_ir_path=si_path,
        output_path=tmp_path / "out.pptx",
        debug_dir=tmp_path / "debug",
        image_fit_mode="stretch",
    )
    renderer = PptxRenderer(cfg)
    report = renderer.run()

    img_el = report["elements"][0]
    assert img_el["image_fit_mode"] == "stretch"
    # In stretch mode, slot == rendered (forced)
    assert img_el["slot_bbox"]["w"] == img_el["rendered_bbox"]["w"]


def test_render_report_records_image_slot_and_rendered_bbox(tmp_path: Path):
    from photo2slide.render.pptx_renderer import PptxRenderer, PptxRenderConfig

    img_path = tmp_path / "test_img.jpg"
    Image.new("RGB", (800, 600)).save(img_path)

    slide_ir = {
        "slide": {"width": 13.333333, "height": 7.5, "aspect_ratio": "16:9"},
        "elements": [{
            "id": "el_img_1", "kind": "image",
            "bbox": {"x": 2.0, "y": 1.5, "w": 5.0, "h": 3.0},
            "source_region_id": "r_img_1",
            "asset_path": str(img_path),
            "metadata": {},
        }],
        "background": {"type": "solid", "color": "#FFFFFF"},
    }
    si_path = tmp_path / "slide_ir.json"
    si_path.write_text(json.dumps(slide_ir))

    cfg = PptxRenderConfig(
        slide_ir_path=si_path,
        output_path=tmp_path / "out.pptx",
        debug_dir=tmp_path / "debug",
        image_fit_mode="contain",
    )
    renderer = PptxRenderer(cfg)
    report = renderer.run()

    img_el = report["elements"][0]
    assert "slot_bbox" in img_el
    assert "rendered_bbox" in img_el
    assert "asset_size" in img_el
    assert img_el["asset_size"] == [800, 600]
    assert "asset_aspect_ratio" in img_el
    assert "slot_aspect_ratio" in img_el
    assert "rendered_aspect_ratio" in img_el
    assert "aspect_error_pct" in img_el
    assert "aspect_preserved" in img_el


def test_render_report_records_image_aspect_audit(tmp_path: Path):
    from photo2slide.render.pptx_renderer import PptxRenderer, PptxRenderConfig

    img_path = tmp_path / "test_img.jpg"
    Image.new("RGB", (800, 600)).save(img_path)

    slide_ir = {
        "slide": {"width": 13.333333, "height": 7.5, "aspect_ratio": "16:9"},
        "elements": [{
            "id": "el_img_1", "kind": "image",
            "bbox": {"x": 2.0, "y": 1.5, "w": 5.0, "h": 3.0},
            "source_region_id": "r_img_1",
            "asset_path": str(img_path),
        }],
        "background": {"type": "solid", "color": "#FFFFFF"},
    }
    si_path = tmp_path / "slide_ir.json"
    si_path.write_text(json.dumps(slide_ir))

    cfg = PptxRenderConfig(
        slide_ir_path=si_path,
        output_path=tmp_path / "out.pptx",
        debug_dir=tmp_path / "debug",
        image_fit_mode="contain",
    )
    renderer = PptxRenderer(cfg)
    report = renderer.run()

    audit = report["image_aspect_audit"]
    assert audit["image_count"] == 1
    assert audit["image_fit_mode"] == "contain"
    assert audit["max_aspect_error_pct"] is not None
    assert audit["mean_aspect_error_pct"] is not None
    assert audit["distorted_image_count"] == 0


# ============================================================================
# Phase5 image bbox protection
# ============================================================================


def test_phase5_does_not_modify_existing_image_bbox():
    from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir

    slide_ir = {
        "slide": {"width": 13.333333, "height": 7.5, "aspect_ratio": "16:9"},
        "elements": [
            {"id": "el_img_1", "kind": "image",
             "bbox": {"x": 2.0, "y": 1.0, "w": 4.0, "h": 3.0},
             "asset_path": "images/test.jpg"},
            {"id": "el_text_1", "kind": "text",
             "bbox": {"x": 0.5, "y": 0.5, "w": 1.0, "h": 0.3},
             "text": "Hello"},
        ],
        "background": {"type": "solid", "color": "#FFFFFF"},
    }
    vp_ir = {
        "primitives": [
            {"id": "vp_1", "primitive_type": "rect", "role": "panel_border",
             "bbox": {"x": 1.5, "y": 0.5, "w": 5.0, "h": 4.0},
             "style": {"fill_color": None, "line_color": "#CCC", "line_width": 1.0, "dash": False, "opacity": 1.0},
             "z_order": 0, "confidence": 0.9},
        ],
    }

    enriched, report = merge_visual_primitives_into_slide_ir(slide_ir, vp_ir)
    assert report["existing_image_bbox_modified_count"] == 0
    assert report["existing_image_asset_modified_count"] == 0

    # Verify image element untouched
    img_el = [e for e in enriched["elements"] if e["kind"] == "image"][0]
    assert img_el["bbox"]["x"] == 2.0
    assert img_el["bbox"]["y"] == 1.0
    assert img_el["bbox"]["w"] == 4.0
    assert img_el["asset_path"] == "images/test.jpg"


def test_phase5_does_not_modify_existing_image_asset_ref():
    from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir

    slide_ir = {
        "slide": {"width": 13.333333, "height": 7.5, "aspect_ratio": "16:9"},
        "elements": [
            {"id": "el_img_1", "kind": "image",
             "bbox": {"x": 1.0, "y": 1.0, "w": 2.0, "h": 2.0},
             "asset_path": "images/photo.jpg",
             "asset_abs_path": "/abs/path/photo.jpg"},
        ],
        "background": {"type": "solid", "color": "#FFFFFF"},
    }
    # Empty visual primitives
    vp_ir = {"primitives": []}

    enriched, report = merge_visual_primitives_into_slide_ir(slide_ir, vp_ir)
    assert report["existing_image_asset_modified_count"] == 0
    img = [e for e in enriched["elements"] if e["kind"] == "image"][0]
    assert img["asset_path"] == "images/photo.jpg"
    assert img["asset_abs_path"] == "/abs/path/photo.jpg"


# ============================================================================
# prepare_slide_ir full_slide crop_info
# ============================================================================


def test_prepare_slide_ir_crop_info_full_slide(tmp_path: Path):
    """Integration: full_slide mode crop_info has correct fields."""
    from photo2slide.cli.prepare_slide_ir import main

    # Minimal setup with actual files
    manifest_dir = tmp_path / "mineru" / "test"
    manifest_dir.mkdir(parents=True)
    manifest = {
        "ok": True, "run_id": "test",
        "input": {"path": "input/test.jpeg", "file_name": "test.jpeg"},
        "outputs": {"root_dir": str(manifest_dir)},
    }
    (manifest_dir / "manifest.json").write_text(json.dumps(manifest))
    # Create a minimal test image
    img_dir = manifest_dir / "input"
    img_dir.mkdir(parents=True)
    Image.new("RGB", (100, 100)).save(img_dir / "test.jpeg")

    regions = [{
        "id": "r1", "bbox_px": [10, 10, 50, 50],
        "metadata": {"page_size": [100.0, 100.0], "render_candidate": True},
        "text": "test",
        "phase2": {"filter_action": "keep"},
        "region_type": "text", "source_type": "text",
    }]
    regions_path = tmp_path / "regions.json"
    regions_path.write_text(json.dumps(regions))

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    main([
        "--manifest", str(manifest_dir / "manifest.json"),
        "--regions", str(regions_path),
        "--output-dir", str(output_dir),
        "--coordinate-mode", "full_slide",
        "--slide-width", "13.333333",
        "--slide-height", "7.5",
    ])

    # Check 03_crop_info.json
    crop_info = json.loads((output_dir / "03_crop_info.json").read_text())
    assert crop_info["crop_to_content"] is False
    assert crop_info["coordinate_mode"] == "full_slide"
    assert "source_image_size" in crop_info

    # Check 05_slide_ir.json metadata
    slide_ir = json.loads((output_dir / "05_slide_ir.json").read_text())
    assert slide_ir["metadata"]["coordinate_mode"] == "full_slide"
    assert slide_ir["metadata"]["crop_to_content"] is False


def test_prepare_slide_ir_content_crop_explicit(tmp_path: Path):
    from photo2slide.cli.prepare_slide_ir import main

    manifest_dir = tmp_path / "mineru" / "test2"
    manifest_dir.mkdir(parents=True)
    manifest = {
        "ok": True, "run_id": "test2",
        "input": {"path": "input/test.jpeg", "file_name": "test.jpeg"},
        "outputs": {"root_dir": str(manifest_dir)},
    }
    (manifest_dir / "manifest.json").write_text(json.dumps(manifest))
    img_dir = manifest_dir / "input"
    img_dir.mkdir(parents=True)
    Image.new("RGB", (200, 150)).save(img_dir / "test.jpeg")

    regions = [{
        "id": "r1", "bbox_px": [30, 20, 170, 130],
        "metadata": {"page_size": [200.0, 150.0], "render_candidate": True},
        "text": "hello",
        "phase2": {"filter_action": "keep"},
        "region_type": "text", "source_type": "text",
    }]
    regions_path = tmp_path / "regions.json"
    regions_path.write_text(json.dumps(regions))

    output_dir = tmp_path / "output"
    output_dir.mkdir()

    main([
        "--manifest", str(manifest_dir / "manifest.json"),
        "--regions", str(regions_path),
        "--output-dir", str(output_dir),
        "--coordinate-mode", "content_crop",
        "--slide-width", "13.333333",
        "--slide-height", "7.5",
    ])

    crop_info = json.loads((output_dir / "03_crop_info.json").read_text())
    assert crop_info["crop_to_content"] is True
    assert crop_info["coordinate_mode"] == "content_crop"

    slide_ir = json.loads((output_dir / "05_slide_ir.json").read_text())
    assert slide_ir["metadata"]["coordinate_mode"] == "content_crop"
    assert slide_ir["metadata"]["crop_to_content"] is True
