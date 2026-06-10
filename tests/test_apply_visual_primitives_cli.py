"""Tests for Phase 5A-1 CLI: apply_visual_primitives + merge (v7.1.1)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from photo2slide.phase5.visual_primitive_merge import (
    merge_visual_primitives_into_slide_ir,
    _point_oob, _bbox_valid_and_in_bounds,
)
from photo2slide.schema.visual_primitive_ir import load_visual_primitives
from photo2slide.schema.slide_ir import load_slide_ir, validate_slide_ir

FIXTURE_SHAPES = Path(__file__).resolve().parent / "fixtures/visual_primitives/simple_shapes.json"
FIXTURE_EMPTY  = Path(__file__).resolve().parent / "fixtures/slide_ir/empty_slide.json"


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


def _run_cli(*extra_args: str) -> subprocess.CompletedProcess:
    """Run apply_visual_primitives and return the CompletedProcess."""
    return subprocess.run(
        [sys.executable, "-m", "photo2slide.cli.apply_visual_primitives",
         "--slide-ir", str(FIXTURE_EMPTY),
         "--visual-primitives", str(FIXTURE_SHAPES),
         "--output", "/tmp/vp_test_out.json",
         *extra_args],
        capture_output=True, text=True,
    )


def _make_mixed_bad_vp(tmp_path: Path) -> Path:
    """Create a visual-primitives file with 1 good + 1 unsupported + 1 OOB."""
    vp = {
        "schema_version": "visual_primitive_ir_v1",
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "primitives": [
            {"id": "vp_good", "primitive_type": "rect",
             "bbox": {"x": 1, "y": 1, "w": 2, "h": 1},
             "style": {}, "z_order": 0, "confidence": 1.0},
            {"id": "vp_bad_triangle", "primitive_type": "triangle",
             "bbox": {"x": 1, "y": 3, "w": 2, "h": 1},
             "style": {}, "z_order": 0, "confidence": 1.0},
            {"id": "vp_oob", "primitive_type": "rect",
             "bbox": {"x": 100, "y": 1, "w": 1, "h": 1},
             "style": {}, "z_order": 0, "confidence": 1.0},
        ],
    }
    p = tmp_path / "mixed_bad.json"
    p.write_text(json.dumps(vp))
    return p


# ---------------------------------------------------------------------------
# v7.1.1: return-code policy tests (P1)
# ---------------------------------------------------------------------------


def test_non_strict_returns_zero_with_dropped_primitives(tmp_path: Path):
    """non-strict: dropped primitives → output generated → return 0."""
    bad = _make_mixed_bad_vp(tmp_path)
    out = tmp_path / "out.json"
    report = tmp_path / "report.json"

    result = subprocess.run(
        [sys.executable, "-m", "photo2slide.cli.apply_visual_primitives",
         "--slide-ir", str(FIXTURE_EMPTY),
         "--visual-primitives", str(bad),
         "--output", str(out),
         "--report", str(report)],
        capture_output=True, text=True,
    )

    assert result.returncode == 0, f"non-strict should return 0, got {result.returncode}"
    assert out.exists()
    assert report.exists()

    rpt = json.loads(report.read_text())
    assert rpt["ok"] is False
    assert rpt["dropped_primitive_count"] == 2
    assert rpt["unsupported_primitive_count"] == 1
    assert rpt["bbox_out_of_bounds_count"] == 1
    assert rpt["shape_element_count"] == 1  # only vp_good

    # Output SlideIR valid
    si = json.loads(out.read_text())
    errors = validate_slide_ir(si)
    assert errors == []


def test_strict_returns_nonzero_with_dropped_primitives(tmp_path: Path):
    """strict: dropped primitives → return non-zero."""
    bad = _make_mixed_bad_vp(tmp_path)
    out = tmp_path / "out.json"
    report = tmp_path / "report.json"

    result = subprocess.run(
        [sys.executable, "-m", "photo2slide.cli.apply_visual_primitives",
         "--slide-ir", str(FIXTURE_EMPTY),
         "--visual-primitives", str(bad),
         "--output", str(out),
         "--report", str(report),
         "--strict"],
        capture_output=True, text=True,
    )

    assert result.returncode != 0, f"strict should return non-zero, got {result.returncode}"
    assert out.exists()  # still generated for debug
    assert report.exists()

    rpt = json.loads(report.read_text())
    assert rpt["ok"] is False
    assert rpt["dropped_primitive_count"] == 2


def test_simple_shapes_non_strict_returns_zero():
    """non-strict with valid simple_shapes → return 0."""
    result = _run_cli()
    assert result.returncode == 0


def test_simple_shapes_strict_returns_zero():
    """strict with valid simple_shapes → return 0."""
    result = _run_cli("--strict")
    assert result.returncode == 0


def test_missing_file_returns_nonzero():
    """Missing SlideIR file → return non-zero regardless of strict."""
    result = subprocess.run(
        [sys.executable, "-m", "photo2slide.cli.apply_visual_primitives",
         "--slide-ir", "/nonexistent/file.json",
         "--visual-primitives", str(FIXTURE_SHAPES),
         "--output", "/tmp/out.json"],
        capture_output=True, text=True,
    )
    assert result.returncode != 0


def test_strict_help_text_matches_behavior():
    """--strict help mentions 'non-zero', not 'Fail immediately'."""
    result = subprocess.run(
        [sys.executable, "-m", "photo2slide.cli.apply_visual_primitives", "--help"],
        capture_output=True, text=True,
    )
    # Should NOT say "Fail immediately"
    assert "Fail immediately" not in result.stdout, \
        f"help should not say 'Fail immediately': {result.stdout}"
    # Should mention non-zero return
    assert "non-zero" in result.stdout or "Return non-zero" in result.stdout, \
        f"help should mention non-zero return: {result.stdout}"


def test_default_report_path_exists_on_success():
    out = Path("/tmp/vp_test_output2.json")
    expected = out.parent / "08_visual_enrichment_report.json"
    expected.unlink(missing_ok=True)

    subprocess.run(
        [sys.executable, "-m", "photo2slide.cli.apply_visual_primitives",
         "--slide-ir", str(FIXTURE_EMPTY),
         "--visual-primitives", str(FIXTURE_SHAPES),
         "--output", str(out)],
        check=True, capture_output=True,
    )
    assert expected.exists()


# ---------------------------------------------------------------------------
# v7.1 legacy regression tests (keep passing)
# ---------------------------------------------------------------------------


def test_oob_primitive_is_dropped():
    si = load_slide_ir(FIXTURE_EMPTY)
    vp = {
        "schema_version": "visual_primitive_ir_v1",
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "primitives": [
            {"id": "vp_good", "primitive_type": "rect",
             "bbox": {"x": 1, "y": 1, "w": 2, "h": 1},
             "style": {}, "z_order": 0, "confidence": 1.0},
            {"id": "vp_oob", "primitive_type": "rect",
             "bbox": {"x": 100, "y": 1, "w": 1, "h": 1},
             "style": {}, "z_order": 0, "confidence": 1.0},
        ],
    }
    enriched, report = merge_visual_primitives_into_slide_ir(si, vp)
    assert report["bbox_out_of_bounds_count"] == 1
    assert report["dropped_primitive_count"] == 1
    assert report["shape_element_count"] == 1
    shapes = enriched["elements"]
    assert len(shapes) == 1
    assert shapes[0]["source_region_id"] == "vp_good"
    errors = validate_slide_ir(enriched)
    assert errors == []


def test_unsupported_primitive_is_dropped_non_strict():
    si = load_slide_ir(FIXTURE_EMPTY)
    vp = {
        "schema_version": "visual_primitive_ir_v1",
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "primitives": [
            {"id": "vp_good", "primitive_type": "rect",
             "bbox": {"x": 1, "y": 1, "w": 2, "h": 1},
             "style": {}, "z_order": 0, "confidence": 1.0},
            {"id": "vp_bad", "primitive_type": "triangle",
             "bbox": {"x": 1, "y": 3, "w": 2, "h": 1},
             "style": {}, "z_order": 0, "confidence": 1.0},
        ],
    }
    enriched, report = merge_visual_primitives_into_slide_ir(si, vp)
    assert report["unsupported_primitive_count"] == 1
    assert report["dropped_primitive_count"] == 1
    shapes = enriched["elements"]
    assert len(shapes) == 1
    assert shapes[0]["source_region_id"] == "vp_good"


def test_line_oob_start_is_dropped():
    si = load_slide_ir(FIXTURE_EMPTY)
    vp = {
        "schema_version": "visual_primitive_ir_v1",
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "primitives": [
            {"id": "vp_l1", "primitive_type": "line",
             "start": {"x": -1, "y": 2}, "end": {"x": 5, "y": 2},
             "style": {}, "z_order": 0, "confidence": 1.0},
        ],
    }
    _, report = merge_visual_primitives_into_slide_ir(si, vp)
    assert report["shape_element_count"] == 0
    assert report["dropped_primitive_count"] == 1


def test_line_oob_end_is_dropped():
    si = load_slide_ir(FIXTURE_EMPTY)
    vp = {
        "schema_version": "visual_primitive_ir_v1",
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "primitives": [
            {"id": "vp_l2", "primitive_type": "line",
             "start": {"x": 2, "y": 2}, "end": {"x": 20, "y": 2},
             "style": {}, "z_order": 0, "confidence": 1.0},
        ],
    }
    _, report = merge_visual_primitives_into_slide_ir(si, vp)
    assert report["shape_element_count"] == 0
    assert report["dropped_primitive_count"] == 1


def test_point_oob_helper():
    assert _point_oob(-0.1, 1, 10, 10) is True
    assert _point_oob(1, -0.1, 10, 10) is True
    assert _point_oob(10.1, 1, 10, 10) is True
    assert _point_oob(1, 10.1, 10, 10) is True
    assert _point_oob(5, 5, 10, 10) is False


def test_bbox_valid_and_in_bounds():
    ok, _ = _bbox_valid_and_in_bounds({"x": 1, "y": 1, "w": 5, "h": 3}, 10, 10)
    assert ok is True
    ok, reason = _bbox_valid_and_in_bounds({"x": 1, "y": 1, "w": 0, "h": 1}, 10, 10)
    assert ok is False and reason == "invalid_bbox"
    ok, reason = _bbox_valid_and_in_bounds({"x": 9, "y": 9, "w": 2, "h": 2}, 10, 10)
    assert ok is False and reason == "bbox_out_of_bounds"


def test_valid_simple_shapes_still_pass():
    si = load_slide_ir(FIXTURE_EMPTY)
    vp = load_visual_primitives(FIXTURE_SHAPES)
    enriched, report = merge_visual_primitives_into_slide_ir(si, vp)
    assert report["ok"] is True
    assert report["shape_element_count"] == 6
    assert report["dropped_primitive_count"] == 0
    errors = validate_slide_ir(enriched)
    assert errors == []
