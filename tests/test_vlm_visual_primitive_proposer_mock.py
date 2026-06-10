"""Tests for Phase 5A-2V: mock VLM proposer end-to-end pipeline."""

import json
import os
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

from photo2slide.phase5.vlm_visual_primitive_proposer import propose_and_validate
from photo2slide.phase5.vlm_visual_primitive_validator import VISUAL_PRIMITIVE_SCHEMA


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


def _minimal_slide_ir() -> dict:
    return {
        "slide": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "elements": [],
    }


def test_mock_backend_returns_raw_json():
    """propose_and_validate with backend=mock returns raw proposal + visual_ir."""
    raw, vp_ir, report = propose_and_validate(
        "/nonexistent.jpg", slide_ir=_minimal_slide_ir(), backend="mock",
    )
    assert raw["schema_version"] == "vlm_visual_primitive_proposal_v1"
    assert len(raw["primitives"]) >= 7
    assert report["backend"] == "mock"


def test_mock_outputs_visual_primitive_ir():
    """Mock output is valid VisualPrimitiveIR."""
    _, vp_ir, report = propose_and_validate(
        "/nonexistent.jpg", slide_ir=_minimal_slide_ir(), backend="mock",
    )
    assert vp_ir["schema_version"] == VISUAL_PRIMITIVE_SCHEMA
    assert len(vp_ir["primitives"]) >= 6
    assert report["kept_primitive_count"] >= 6

    # Expected counts from mock
    shape_hist = report["shape_type_histogram"]
    assert shape_hist.get("ellipse", 0) >= 4
    assert shape_hist.get("line", 0) >= 1
    assert shape_hist.get("rect", 0) >= 2

    role_hist = report["role_histogram"]
    assert role_hist.get("number_marker", 0) >= 4
    assert role_hist.get("vertical_rule", 0) >= 1
    assert role_hist.get("panel_border", 0) >= 1
    assert role_hist.get("background_block", 0) >= 1


def test_mock_primitives_have_slide_coords():
    """Converted primitives have slide-inch coordinates."""
    _, vp_ir, _ = propose_and_validate(
        "/nonexistent.jpg", slide_ir=_minimal_slide_ir(), backend="mock",
    )
    for p in vp_ir["primitives"]:
        if p["primitive_type"] == "line":
            assert "start" in p
            assert "end" in p
        else:
            bbox = p["bbox"]
            assert 0 <= bbox["x"] <= 13.34
            assert 0 <= bbox["y"] <= 7.5
            assert bbox["w"] > 0
            assert bbox["h"] > 0


def test_mock_primitives_can_merge_and_render(tmp_workdir: Path):
    """Mock primitives → merge → render → PPTX."""
    from photo2slide.phase5.visual_primitive_merge import merge_visual_primitives_into_slide_ir
    from photo2slide.render.pptx_renderer import PptxRenderer, PptxRenderConfig

    _, vp_ir, _ = propose_and_validate(
        "/nonexistent.jpg", slide_ir=_minimal_slide_ir(), backend="mock",
    )

    enriched, merge_rpt = merge_visual_primitives_into_slide_ir(
        _minimal_slide_ir(), vp_ir,
    )
    assert merge_rpt["ok"] is True
    assert merge_rpt["shape_element_count"] >= 6

    # Render
    si_path = tmp_workdir / "si.json"
    si_path.write_text(json.dumps(enriched))
    out_pptx = tmp_workdir / "out.pptx"
    debug = tmp_workdir / "debug"; debug.mkdir(parents=True, exist_ok=True)

    cfg = PptxRenderConfig(slide_ir_path=si_path, output_path=out_pptx, debug_dir=debug)
    report = PptxRenderer(cfg).run()

    assert report["ok"] is True
    assert report["shape_element_count"] >= 6
    assert report["rendered_shape_count"] >= 6
    assert report["failed_shape_count"] == 0
    assert out_pptx.exists()
    assert out_pptx.stat().st_size > 0


def test_vlm_unknown_shape_does_not_crash(tmp_workdir: Path):
    """propose_and_validate drops unknown types gracefully."""
    raw = {
        "schema_version": "vlm_visual_primitive_proposal_v1",
        "image_size": {"width": 1280, "height": 720},
        "primitives": [
            {"id": "bad", "primitive_type": "triangle", "role": "fancy",
             "bbox_px": [10, 10, 100, 100],
             "style": {}, "confidence": 0.9},
        ],
    }
    from photo2slide.phase5.vlm_visual_primitive_validator import (
        validate_and_convert_vlm_proposal_to_visual_ir,
    )
    vp_ir, report = validate_and_convert_vlm_proposal_to_visual_ir(raw)
    assert report["unsupported_primitive_count"] == 1
    assert report["kept_primitive_count"] == 0


def test_vlm_backend_not_configured(tmp_workdir: Path):
    """backend=vlm without API key → error proposal with _vlm_error=True."""
    with mock.patch.dict("os.environ", {}, clear=True):
        raw, vp_ir, report = propose_and_validate(
            "/nonexistent.jpg", slide_ir=_minimal_slide_ir(), backend="vlm",
        )
        assert report["api_call_ok"] is False
        assert report["ok"] is False
