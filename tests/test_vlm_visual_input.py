"""Tests for Phase 5A-2V: VLM visual input preparation."""

import json
import os
from pathlib import Path

import pytest
from PIL import Image

from photo2slide.phase5.vlm_visual_input import (
    prepare_vlm_input_image, draw_vlm_input_overlay,
)


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


def _minimal_slide_ir() -> dict:
    return {
        "slide": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "elements": [
            {"id": "el_1", "kind": "text",
             "bbox": {"x": 1, "y": 1, "w": 3, "h": 0.5}},
        ],
    }


def test_prepare_vlm_input_generates_1280x720(tmp_workdir: Path):
    """Output is exactly 1280×720."""
    img_path = tmp_workdir / "test.jpg"
    Image.new("RGB", (400, 300), color="white").save(img_path)

    img, report = prepare_vlm_input_image(str(img_path), _minimal_slide_ir())
    assert img.size == (1280, 720)
    assert report["ok"] is True
    assert report["output_size"] == [1280, 720]


def test_prepare_vlm_input_with_crop_info(tmp_workdir: Path):
    """With crop_info, mapping_source = phase2_crop_info."""
    img_path = tmp_workdir / "test.jpg"
    Image.new("RGB", (1024, 768), color="white").save(img_path)

    crop_info = {
        "crop_to_content": True,
        "page_size": [368.0, 276.0],
        "content_bbox_mineru": [20.0, 50.0, 350.0, 260.0],
        "content_width": 330.0, "content_height": 210.0,
    }
    img, report = prepare_vlm_input_image(
        str(img_path), _minimal_slide_ir(), crop_info,
    )
    assert img.size == (1280, 720)
    assert report.get("mapping_source") == "phase2_crop_info"


def test_prepare_vlm_input_overlay_exists(tmp_workdir: Path):
    """Overlay image is written and non-empty."""
    img_path = tmp_workdir / "test.jpg"
    Image.new("RGB", (400, 300), color="white").save(img_path)

    img, _ = prepare_vlm_input_image(str(img_path), _minimal_slide_ir())
    overlay = draw_vlm_input_overlay(img, _minimal_slide_ir())

    out = tmp_workdir / "overlay.png"
    overlay.save(out)
    assert out.exists()
    assert out.stat().st_size > 0


def test_prepare_vlm_input_missing_image(tmp_workdir: Path):
    """Missing image → ok=False, no crash."""
    img, report = prepare_vlm_input_image("/nonexistent/img.jpg", _minimal_slide_ir())
    assert report["ok"] is False


def test_prepare_vlm_input_report(tmp_workdir: Path):
    """Report contains expected fields."""
    img_path = tmp_workdir / "test.jpg"
    Image.new("RGB", (500, 375), color="white").save(img_path)

    _, report = prepare_vlm_input_image(str(img_path), _minimal_slide_ir())
    assert "input_image" in report
    assert "output_size" in report
    assert "slide_size" in report
    assert "input_image_size" in report


def test_prepare_vlm_input_cli_outputs_files(tmp_workdir: Path):
    """CLI produces output, overlay, report files."""
    from photo2slide.cli.prepare_vlm_visual_input import main

    img_path = tmp_workdir / "test.jpg"
    Image.new("RGB", (400, 300), color="white").save(img_path)

    si_path = tmp_workdir / "si.json"
    si_path.write_text(json.dumps(_minimal_slide_ir()))

    out_path = tmp_workdir / "output.png"
    overlay_path = tmp_workdir / "overlay.png"
    report_path = tmp_workdir / "report.json"

    exit_code = main([
        "--input-image", str(img_path),
        "--slide-ir", str(si_path),
        "--output", str(out_path),
        "--overlay-output", str(overlay_path),
        "--report", str(report_path),
    ])

    assert exit_code == 0
    assert out_path.exists()
    assert overlay_path.exists()
    assert report_path.exists()

    # Verify output size
    img = Image.open(out_path)
    assert img.size == (1280, 720)

    rpt = json.loads(report_path.read_text())
    assert rpt["ok"] is True
