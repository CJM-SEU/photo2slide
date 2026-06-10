"""Tests for Phase 0 Preprocess CLI: origin_photos → Raw_photos.

No real API calls — tests use mock VLM backend or fake boundary data.
"""

import json
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
import pytest
from PIL import Image

from photo2slide.cli.preprocess_origin_photos import (
    main as preprocess_main,
    _sanitize_run_id,
    _is_valid_input_file,
    _draw_boundary_overlay,
    _perspective_crop,
    _process_one,
)


# ---------------------------------------------------------------------------
# Sanitise run_id
# ---------------------------------------------------------------------------


def test_sanitize_run_id():
    assert _sanitize_run_id("13") == "13"
    assert _sanitize_run_id("File.Name-2") == "File.Name-2"
    assert _sanitize_run_id("bad file name!") == "bad_file_name"


# ---------------------------------------------------------------------------
# Filter inputs
# ---------------------------------------------------------------------------


def test_is_valid_input_file_accepts_jpeg(tmp_path: Path):
    f = tmp_path / "test.jpg"
    Image.new("RGB", (10, 10)).save(f)
    ok, reason = _is_valid_input_file(f)
    assert ok is True
    assert reason is None


def test_is_valid_input_file_rejects_ds_store(tmp_path: Path):
    f = tmp_path / ".DS_Store"
    f.write_text("")
    ok, reason = _is_valid_input_file(f)
    assert ok is False
    assert reason == "macos_ds_store"


def test_is_valid_input_file_rejects_apple_double(tmp_path: Path):
    f = tmp_path / "._12.jpeg"
    f.write_text("")
    ok, reason = _is_valid_input_file(f)
    assert ok is False
    assert reason == "macos_appledouble_metadata"


def test_is_valid_input_file_rejects_hidden_file(tmp_path: Path):
    f = tmp_path / ".hidden.jpg"
    f.write_text("")
    ok, reason = _is_valid_input_file(f)
    assert ok is False
    assert reason == "hidden_file"


def test_is_valid_input_file_rejects_unsupported_suffix(tmp_path: Path):
    f = tmp_path / "doc.pdf"
    f.write_text("some content")
    ok, reason = _is_valid_input_file(f)
    assert ok is False
    assert "unsupported_suffix" in reason


def test_is_valid_input_file_rejects_empty_file(tmp_path: Path):
    f = tmp_path / "empty.jpg"
    f.write_text("")
    ok, reason = _is_valid_input_file(f)
    assert ok is False
    assert reason == "empty_file"


# ---------------------------------------------------------------------------
# Draw boundary overlay
# ---------------------------------------------------------------------------


def test_draw_boundary_overlay_creates_png(tmp_path: Path):
    img = tmp_path / "input.jpg"
    Image.new("RGB", (200, 150), color=(100, 100, 100)).save(img)
    corners = {
        "top_left": [20, 15],
        "top_right": [180, 18],
        "bottom_right": [185, 135],
        "bottom_left": [18, 132],
    }
    out = tmp_path / "overlay.png"
    _draw_boundary_overlay(img, corners, out)
    assert out.exists()
    result = Image.open(out)
    assert result.size == (200, 150)


# ---------------------------------------------------------------------------
# Perspective crop
# ---------------------------------------------------------------------------


def test_perspective_crop_outputs_1280x720(tmp_path: Path):
    img = tmp_path / "input.jpg"
    Image.new("RGB", (1024, 768), color=(200, 200, 200)).save(img)
    corners = {
        "top_left": [50, 40],
        "top_right": [960, 45],
        "bottom_right": [970, 710],
        "bottom_left": [40, 705],
    }
    out = tmp_path / "cropped.jpeg"
    ok, size = _perspective_crop(img, corners, out, output_size=(1280, 720))
    assert ok is True
    assert size == (1280, 720)
    assert out.exists()
    result = Image.open(out)
    assert result.size == (1280, 720)


def test_perspective_crop_saves_correct_format(tmp_path: Path):
    img = tmp_path / "input.jpg"
    Image.new("RGB", (500, 400), color=(150, 150, 150)).save(img)
    corners = {
        "top_left": [30, 25],
        "top_right": [460, 28],
        "bottom_right": [470, 370],
        "bottom_left": [25, 365],
    }
    out = tmp_path / "out.jpeg"
    ok, _ = _perspective_crop(img, corners, out, output_size=(640, 480))
    assert ok is True
    assert out.exists()


def test_perspective_crop_non_existent_input(tmp_path: Path):
    corners = {
        "top_left": [30, 25],
        "top_right": [460, 28],
        "bottom_right": [470, 370],
        "bottom_left": [25, 365],
    }
    out = tmp_path / "out.jpeg"
    ok, size = _perspective_crop(
        tmp_path / "not_exist.jpg", corners, out, output_size=(640, 480),
    )
    assert ok is False


# ---------------------------------------------------------------------------
# Batch CLI — scans only valid image files
# ---------------------------------------------------------------------------


def test_preprocess_scans_origin_photos_only_images(tmp_path: Path):
    """Only .jpg/.jpeg/.png/.webp/.bmp files are picked up."""
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    Image.new("RGB", (100, 100)).save(input_dir / "a.jpg")
    Image.new("RGB", (100, 100)).save(input_dir / "b.jpeg")
    Image.new("RGB", (100, 100)).save(input_dir / "c.png")
    (input_dir / "d.txt").write_text("hello")
    (input_dir / ".DS_Store").write_text("")

    output_dir = tmp_path / "Raw_photos"
    debug_dir = tmp_path / "debug"

    # Use mock VLM that will fail (no API key) → should still count files
    with mock.patch.dict("os.environ", {}, clear=True):
        ret = preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(debug_dir),
            "--backend", "vlm",
            "--continue-on-error", "true",
        ])
    # 3 valid images discovered, all failed (no API key)
    report_path = debug_dir / "preprocess_batch_report.json"
    assert report_path.exists()
    report = json.loads(report_path.read_text())
    assert report["total_count"] == 3
    assert report["total_discovered_files"] == 3  # DS_Store + txt excluded


# ---------------------------------------------------------------------------
# Ignore hidden files
# ---------------------------------------------------------------------------


def test_preprocess_ignores_ds_store_and_hidden_files(tmp_path: Path):
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    Image.new("RGB", (100, 100)).save(input_dir / "good.jpg")
    (input_dir / ".DS_Store").write_text("")       # no image extension → not glob-matched
    (input_dir / "._hidden.jpg").write_text("a")    # glob-matched but rejected
    (input_dir / ".hidden.jpg").write_text("a")     # glob-matched but rejected

    output_dir = tmp_path / "Raw_photos"
    debug_dir = tmp_path / "debug"

    with mock.patch.dict("os.environ", {}, clear=True):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(debug_dir),
            "--backend", "vlm",
            "--continue-on-error", "true",
        ])
    report = json.loads((debug_dir / "preprocess_batch_report.json").read_text())
    assert report["total_count"] == 1
    # ._hidden.jpg and .hidden.jpg match *.jpg glob → 3 files discovered
    assert report["total_discovered_files"] == 3
    assert len(report["skipped_files"]) == 2


# ---------------------------------------------------------------------------
# Output stem preserved, always .jpeg
# ---------------------------------------------------------------------------


def test_preprocess_keeps_stem_and_outputs_jpeg(tmp_path: Path):
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    # Input is .png, output should be .jpeg
    Image.new("RGB", (100, 100)).save(input_dir / "mypic.png")
    output_dir = tmp_path / "Raw_photos"

    from photo2slide.phase0.slide_boundary_vlm import detect_slide_boundary_vlm

    def mock_detect(*args, **kwargs):
        return {
            "ok": True,
            "parse_ok": True,
            "parsed": {
                "schema_version": "slide_boundary_proposal_v1",
                "image_size": {"width": 100, "height": 100},
                "corners_px": {
                    "top_left": [10, 5],
                    "top_right": [90, 5],
                    "bottom_right": [90, 85],
                    "bottom_left": [10, 85],
                },
                "confidence": 0.9,
            },
            "raw_text": '{"test":1}',
            "raw_response": {},
        }

    with mock.patch(
        "photo2slide.phase0.slide_boundary_vlm.detect_slide_boundary_vlm",
        side_effect=mock_detect,
    ), mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(tmp_path / "debug"),
            "--backend", "vlm",
            "--overwrite", "true",
            "--output-width", "320",
            "--output-height", "240",
        ])

    # Output should be mypic.jpeg (not mypic.png)
    out_path = output_dir / "mypic.jpeg"
    assert out_path.exists(), f"Expected {out_path} to exist"
    result = Image.open(out_path)
    assert result.size == (320, 240)


# ---------------------------------------------------------------------------
# Skip existing when overwrite=false
# ---------------------------------------------------------------------------


def test_preprocess_skip_existing_when_overwrite_false(tmp_path: Path):
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    Image.new("RGB", (100, 100)).save(input_dir / "pic.jpg")
    output_dir = tmp_path / "Raw_photos"
    output_dir.mkdir()
    (output_dir / "pic.jpeg").write_text("existing-output")

    from photo2slide.phase0.slide_boundary_vlm import detect_slide_boundary_vlm

    mock_detect_called = []

    def mock_detect(*args, **kwargs):
        mock_detect_called.append(1)
        return {"ok": True, "parse_ok": True, "parsed": None,
                "raw_text": "", "raw_response": {}}

    with mock.patch(
        "photo2slide.phase0.slide_boundary_vlm.detect_slide_boundary_vlm",
        side_effect=mock_detect,
    ):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(tmp_path / "debug"),
            "--overwrite", "false",
        ])

    # VLM should NOT have been called (skipped existing)
    assert len(mock_detect_called) == 0

    report = json.loads((tmp_path / "debug" / "preprocess_batch_report.json").read_text())
    assert report["skipped_count"] == 1
    assert report["runs"][0]["status"] == "skipped_existing"


# ---------------------------------------------------------------------------
# Overwrite=true replaces output
# ---------------------------------------------------------------------------


def test_preprocess_overwrite_true_replaces_output(tmp_path: Path):
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    Image.new("RGB", (128, 96)).save(input_dir / "pic.jpg")
    output_dir = tmp_path / "Raw_photos"
    output_dir.mkdir()
    (output_dir / "pic.jpeg").write_text("old-content")

    def mock_detect(*args, **kwargs):
        return {
            "ok": True, "parse_ok": True,
            "parsed": {
                "schema_version": "slide_boundary_proposal_v1",
                "image_size": {"width": 128, "height": 96},
                "corners_px": {
                    "top_left": [10, 5],
                    "top_right": [118, 5],
                    "bottom_right": [118, 86],
                    "bottom_left": [10, 86],
                },
                "confidence": 0.9,
            },
            "raw_text": "{}", "raw_response": {},
        }

    with mock.patch(
        "photo2slide.phase0.slide_boundary_vlm.detect_slide_boundary_vlm",
        side_effect=mock_detect,
    ), mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(tmp_path / "debug"),
            "--overwrite", "true",
            "--output-width", "320",
            "--output-height", "240",
        ])

    # Output should exist and be a proper JPEG (not old content)
    out_path = output_dir / "pic.jpeg"
    assert out_path.exists()
    # Verify it's an image, not the old text content
    img = Image.open(out_path)
    assert img.size == (320, 240)


# ---------------------------------------------------------------------------
# Failed boundary does not write Raw_photos output
# ---------------------------------------------------------------------------


def test_preprocess_failed_boundary_does_not_write_raw_photo(tmp_path: Path):
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    Image.new("RGB", (200, 150)).save(input_dir / "fail.jpg")
    output_dir = tmp_path / "Raw_photos"

    def mock_detect_fail(*args, **kwargs):
        return {
            "ok": True, "parse_ok": True,
            "parsed": {
                "schema_version": "slide_boundary_proposal_v1",
                "image_size": {"width": 200, "height": 150},
                "corners_px": {
                    "top_left": [0, 0],
                    "top_right": [500, 0],  # out of bounds!
                    "bottom_right": [500, 500],
                    "bottom_left": [0, 500],
                },
                "confidence": 0.0,  # very low
            },
            "raw_text": "{}", "raw_response": {},
        }

    with mock.patch(
        "photo2slide.phase0.slide_boundary_vlm.detect_slide_boundary_vlm",
        side_effect=mock_detect_fail,
    ), mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(tmp_path / "debug"),
            "--continue-on-error", "true",
        ])

    # Raw_photos/fail.jpeg should NOT exist
    assert not (output_dir / "fail.jpeg").exists()

    report = json.loads((tmp_path / "debug" / "preprocess_batch_report.json").read_text())
    assert report["failed_count"] == 1
    assert report["runs"][0]["ok"] is False


# ---------------------------------------------------------------------------
# Batch report counts success/failed/skipped
# ---------------------------------------------------------------------------


def test_preprocess_batch_report_counts_success_failed_skipped(tmp_path: Path):
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    # File 1: will succeed
    Image.new("RGB", (100, 100)).save(input_dir / "good.jpg")
    # File 2: will have low confidence → fail
    Image.new("RGB", (100, 100)).save(input_dir / "bad.jpg")
    output_dir = tmp_path / "Raw_photos"
    # File 3: pre-existing → skipped
    img3 = Image.new("RGB", (100, 100))
    img3.save(input_dir / "skip.jpg")
    output_dir.mkdir()
    img3.save(output_dir / "skip.jpeg")

    def mock_detect(image_path, *args, **kwargs):
        fname = str(image_path)
        if "bad" in fname:
            return {
                "ok": True, "parse_ok": True,
                "parsed": {
                    "schema_version": "slide_boundary_proposal_v1",
                    "image_size": {"width": 100, "height": 100},
                    "corners_px": {
                        "top_left": [5, 3], "top_right": [93, 3],
                        "bottom_right": [93, 88], "bottom_left": [5, 88],
                    },
                    "confidence": 0.2,  # below threshold → fail
                },
                "raw_text": "{}", "raw_response": {},
            }
        else:
            return {
                "ok": True, "parse_ok": True,
                "parsed": {
                    "schema_version": "slide_boundary_proposal_v1",
                    "image_size": {"width": 100, "height": 100},
                    "corners_px": {
                        "top_left": [5, 3], "top_right": [93, 3],
                        "bottom_right": [93, 88], "bottom_left": [5, 88],
                    },
                    "confidence": 0.9,
                },
                "raw_text": "{}", "raw_response": {},
            }

    with mock.patch(
        "photo2slide.phase0.slide_boundary_vlm.detect_slide_boundary_vlm",
        side_effect=mock_detect,
    ), mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(tmp_path / "debug"),
            "--overwrite", "false",
            "--continue-on-error", "true",
            "--output-width", "320",
            "--output-height", "240",
        ])

    report = json.loads((tmp_path / "debug" / "preprocess_batch_report.json").read_text())
    assert report["success_count"] == 1
    assert report["failed_count"] == 1
    assert report["skipped_count"] == 1
    assert report["ok"] is False  # batch not fully ok due to 1 failure


# ---------------------------------------------------------------------------
# Debug artifacts are written
# ---------------------------------------------------------------------------


def test_preprocess_debug_artifacts_written(tmp_path: Path):
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    Image.new("RGB", (100, 100)).save(input_dir / "a.jpg")
    output_dir = tmp_path / "Raw_photos"
    debug_dir = tmp_path / "debug"

    def mock_detect(*args, **kwargs):
        return {
            "ok": True, "parse_ok": True,
            "parsed": {
                "schema_version": "slide_boundary_proposal_v1",
                "image_size": {"width": 100, "height": 100},
                "corners_px": {
                    "top_left": [10, 5], "top_right": [90, 5],
                    "bottom_right": [90, 85], "bottom_left": [10, 85],
                },
                "confidence": 0.88,
                "reason": "test",
            },
            "raw_text": "model output text",
            "raw_response": {"status_code": 200},
        }

    with mock.patch(
        "photo2slide.phase0.slide_boundary_vlm.detect_slide_boundary_vlm",
        side_effect=mock_detect,
    ), mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(debug_dir),
            "--output-width", "320",
            "--output-height", "240",
        ])

    run_debug = debug_dir / "a"
    assert run_debug.is_dir()
    assert (run_debug / "00_input.jpg").exists()
    assert (run_debug / "01_vlm_raw_text.txt").exists()
    assert (run_debug / "01_vlm_raw.json").exists()
    assert (run_debug / "01_vlm_response.json").exists()
    assert (run_debug / "02_boundary_overlay.png").exists()
    assert (run_debug / "03_cropped_ppt.jpeg").exists()
    assert (run_debug / "04_preprocess_report.json").exists()

    # Verify report content
    rpt = json.loads((run_debug / "04_preprocess_report.json").read_text())
    assert rpt["ok"] is True
    assert rpt["confidence"] == 0.88
    assert rpt["boundary_ok"] is True
    assert rpt["output_image"] is not None

    # Verify raw text
    raw_text = (run_debug / "01_vlm_raw_text.txt").read_text()
    assert raw_text == "model output text"

    # Batch summary files
    assert (debug_dir / "preprocess_batch_report.json").exists()
    assert (debug_dir / "preprocess_batch_summary.csv").exists()


# ---------------------------------------------------------------------------
# Mock VLM backend test (no real API)
# ---------------------------------------------------------------------------


def test_preprocess_mock_vlm_backend(tmp_path: Path):
    """Verify the full _process_one flow with a mock VLM result."""
    input_dir = tmp_path / "origin_photos"
    input_dir.mkdir()
    img = Image.new("RGB", (200, 150))
    img.save(input_dir / "test.jpg")
    output_dir = tmp_path / "Raw_photos"
    debug_dir = tmp_path / "debug"

    def mock_detect(*args, **kwargs):
        return {
            "ok": True, "parse_ok": True,
            "parsed": {
                "schema_version": "slide_boundary_proposal_v1",
                "image_size": {"width": 200, "height": 150},
                "corners_px": {
                    "top_left": [15, 10],
                    "top_right": [185, 10],
                    "bottom_right": [185, 135],
                    "bottom_left": [15, 135],
                },
                "confidence": 0.95,
            },
            "raw_text": '{"test": 1}',
            "raw_response": {},
        }

    with mock.patch(
        "photo2slide.phase0.slide_boundary_vlm.detect_slide_boundary_vlm",
        side_effect=mock_detect,
    ), mock.patch.dict("os.environ", {"P2S_VLM_API_KEY": "test-key"}):
        preprocess_main([
            "--input-dir", str(input_dir),
            "--output-dir", str(output_dir),
            "--debug-dir", str(debug_dir),
            "--output-width", "640",
            "--output-height", "480",
        ])

    # Verify
    assert (output_dir / "test.jpeg").exists()
    out_img = Image.open(output_dir / "test.jpeg")
    assert out_img.size == (640, 480)

    csv = (debug_dir / "preprocess_batch_summary.csv").read_text()
    assert "test" in csv
    assert "True" in csv
