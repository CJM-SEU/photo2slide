"""Tests for VisualPrimitiveIR schema."""

import json
import os
from pathlib import Path

import pytest

from photo2slide.schema.visual_primitive_ir import (
    validate_visual_primitives, SCHEMA_VERSION,
    SUPPORTED_PRIMITIVE_TYPES,
    load_visual_primitives, dump_visual_primitives,
)


FIXTURE_SHAPES = Path(__file__).resolve().parent / "fixtures/visual_primitives/simple_shapes.json"


@pytest.fixture
def tmp_workdir(tmp_path: Path) -> Path:
    origin = Path.cwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(origin)


def test_load_simple_shapes():
    data = load_visual_primitives(FIXTURE_SHAPES)
    assert data["schema_version"] == SCHEMA_VERSION
    prims = data["primitives"]
    assert len(prims) == 6


def test_validate_simple_shapes_passes():
    data = load_visual_primitives(FIXTURE_SHAPES)
    errors = validate_visual_primitives(data)
    assert errors == []


def test_validate_detects_bad_version():
    vp = {"schema_version": "bogus", "slide_size": {"width": 13, "height": 7}, "primitives": []}
    errors = validate_visual_primitives(vp)
    assert any("schema_version" in e for e in errors)


def test_validate_detects_invalid_bbox():
    vp = {
        "schema_version": SCHEMA_VERSION,
        "slide_size": {"width": 13, "height": 7},
        "primitives": [{"id": "vp_1", "primitive_type": "rect",
                         "bbox": {"x": 1, "y": 1, "w": 0, "h": 0},
                         "style": {}, "z_order": 0, "confidence": 1.0}],
    }
    errors = validate_visual_primitives(vp)
    assert any("bbox" in e for e in errors)


def test_validate_unsupported_type():
    vp = {
        "schema_version": SCHEMA_VERSION,
        "slide_size": {"width": 13, "height": 7},
        "primitives": [{"id": "vp_1", "primitive_type": "triangle",
                         "bbox": {"x": 1, "y": 1, "w": 3, "h": 3},
                         "style": {}, "z_order": 0, "confidence": 1.0}],
    }
    errors = validate_visual_primitives(vp)
    assert any("unsupported" in e for e in errors)


def test_validate_line_has_no_bbox_requirement():
    """Line primitives use start/end, not bbox."""
    vp = {
        "schema_version": SCHEMA_VERSION,
        "slide_size": {"width": 13, "height": 7},
        "primitives": [{"id": "vp_l", "primitive_type": "line",
                         "start": {"x": 1, "y": 2}, "end": {"x": 5, "y": 2},
                         "style": {}, "z_order": 0, "confidence": 1.0}],
    }
    errors = validate_visual_primitives(vp)
    assert errors == []


def test_primitive_types_all_supported():
    for pt in ("rect", "roundRect", "ellipse", "line"):
        assert pt in SUPPORTED_PRIMITIVE_TYPES


def test_dump_and_load_roundtrip(tmp_workdir: Path):
    data = load_visual_primitives(FIXTURE_SHAPES)
    out = Path("test_vp.json")
    dump_visual_primitives(data, out)
    reloaded = load_visual_primitives(out)
    assert reloaded == data
