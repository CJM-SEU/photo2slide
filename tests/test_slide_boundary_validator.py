"""Tests for Phase 0 slide boundary validator."""

import pytest

from photo2slide.phase0.slide_boundary_validator import (
    validate_slide_boundary,
    _is_convex_quad,
)
import numpy as np


# ---------------------------------------------------------------------------
# Valid quad
# ---------------------------------------------------------------------------

_VALID_QUAD = {
    "schema_version": "slide_boundary_proposal_v1",
    "image_size": {"width": 1024, "height": 768},
    "corners_px": {
        "top_left": [80, 50],
        "top_right": [930, 55],
        "bottom_right": [940, 700],
        "bottom_left": [75, 695],
    },
    "confidence": 0.92,
    "reason": "Outer slide boundary.",
}


def test_validator_accepts_valid_quad():
    result = validate_slide_boundary(_VALID_QUAD, (1024, 768))
    assert result["boundary_ok"] is True
    assert result["ok"] is True
    assert result["errors"] == []
    assert result["confidence"] == 0.92
    assert result["boundary_type"] == "convex_quad"
    assert result["homography_ok"] is True


# ---------------------------------------------------------------------------
# Null input
# ---------------------------------------------------------------------------


def test_validator_rejects_none():
    result = validate_slide_boundary(None, (1024, 768))
    assert result["boundary_ok"] is False
    assert "parsed_json_is_null" in result["errors"]


# ---------------------------------------------------------------------------
# Missing corners
# ---------------------------------------------------------------------------


def test_validator_rejects_missing_corners():
    bad = {
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": {
            "top_left": [80, 50],
            # missing top_right, bottom_right, bottom_left
        },
        "confidence": 0.9,
    }
    result = validate_slide_boundary(bad, (1024, 768))
    assert result["boundary_ok"] is False
    assert any("missing_corner" in e for e in result["errors"])


# ---------------------------------------------------------------------------
# Out of bounds
# ---------------------------------------------------------------------------


def test_validator_rejects_out_of_bounds():
    bad = {
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": {
            "top_left": [80, 50],
            "top_right": [2000, 55],   # x > 1024
            "bottom_right": [940, 700],
            "bottom_left": [75, 695],
        },
        "confidence": 0.9,
    }
    result = validate_slide_boundary(bad, (1024, 768))
    assert result["boundary_ok"] is False
    assert any("out_of_bounds" in e for e in result["errors"])


# ---------------------------------------------------------------------------
# Non-convex quad
# ---------------------------------------------------------------------------


def test_validator_rejects_non_convex_quad():
    # Self-intersecting "bow-tie" shape (TL-TR swapped with BL-BR)
    bad = {
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": {
            "top_left": [100, 50],
            "top_right": [900, 600],     # this is actually a bottom point
            "bottom_right": [900, 50],   # this is actually a top point
            "bottom_left": [80, 600],
        },
        "confidence": 0.9,
    }
    result = validate_slide_boundary(bad, (1024, 768))
    assert result["boundary_ok"] is False


# ---------------------------------------------------------------------------
# Low confidence
# ---------------------------------------------------------------------------


def test_validator_rejects_low_confidence():
    bad = dict(_VALID_QUAD)
    bad["confidence"] = 0.3
    result = validate_slide_boundary(bad, (1024, 768))
    assert result["boundary_ok"] is False
    assert any("low_confidence" in e for e in result["errors"])


# ---------------------------------------------------------------------------
# Area too small
# ---------------------------------------------------------------------------


def test_validator_rejects_tiny_area():
    # 4 corners all within 10px → area < 5% of image
    bad = {
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": {
            "top_left": [10, 10],
            "top_right": [30, 10],
            "bottom_right": [30, 30],
            "bottom_left": [10, 30],
        },
        "confidence": 0.9,
    }
    result = validate_slide_boundary(bad, (1024, 768))
    assert result["boundary_ok"] is False
    assert any("area_too_small" in e for e in result["errors"])


# ---------------------------------------------------------------------------
# Wrong schema version (warning, not fatal)
# ---------------------------------------------------------------------------


def test_validator_warns_on_wrong_schema_version():
    quad = dict(_VALID_QUAD)
    quad["schema_version"] = "unknown_v2"
    result = validate_slide_boundary(quad, (1024, 768))
    assert result["boundary_ok"] is True  # schema version mismatch is a warning, non-fatal
    assert any("wrong_schema_version" in w for w in result["warnings"])


# ---------------------------------------------------------------------------
# Image size mismatch (warning, not fatal)
# ---------------------------------------------------------------------------


def test_validator_warns_on_image_size_mismatch():
    quad = dict(_VALID_QUAD)
    quad["image_size"] = {"width": 800, "height": 600}
    result = validate_slide_boundary(quad, (1024, 768))
    assert any("image_size_mismatch" in w for w in result["warnings"])


# ---------------------------------------------------------------------------
# Corners_px not a dict
# ---------------------------------------------------------------------------


def test_validator_rejects_non_dict_corners():
    bad = {
        "schema_version": "slide_boundary_proposal_v1",
        "image_size": {"width": 1024, "height": 768},
        "corners_px": "not a dict",
        "confidence": 0.9,
    }
    result = validate_slide_boundary(bad, (1024, 768))
    assert result["boundary_ok"] is False
    assert "corners_px_not_dict" in result["errors"]


# ---------------------------------------------------------------------------
# Convexity helper
# ---------------------------------------------------------------------------


def test_is_convex_quad_true():
    pts = np.array([[0, 0], [100, 0], [100, 80], [0, 80]], dtype=np.float32)
    assert _is_convex_quad(pts) is True


def test_is_convex_quad_false_bowtie():
    # Crossed quadrilateral
    pts = np.array([[0, 0], [100, 100], [0, 80], [100, 0]], dtype=np.float32)
    assert _is_convex_quad(pts) is False


def test_is_convex_quad_collinear():
    pts = np.array([[0, 0], [50, 0], [100, 0], [100, 80]], dtype=np.float32)
    assert _is_convex_quad(pts) is False


# ---------------------------------------------------------------------------
# Invalid image_size (0 or negative)
# ---------------------------------------------------------------------------


def test_validator_rejects_invalid_image_size():
    bad = dict(_VALID_QUAD)
    bad["image_size"] = {"width": 0, "height": 0}
    result = validate_slide_boundary(bad, (1024, 768))
    assert result["boundary_ok"] is False
    assert "invalid_image_size" in result["errors"]
