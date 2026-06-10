"""Tests for Phase 5A-2 overlay on detected primitives."""

from pathlib import Path
from PIL import Image
import numpy as np

from photo2slide.cli.detect_visual_primitives import _draw_overlay


def test_overlay_on_synthetic_image(tmp_path: Path):
    """Drawing overlay doesn't crash."""
    img_path = tmp_path / "test.jpg"
    Image.new("RGB", (200, 150), color="white").save(img_path)

    vp_ir = {
        "schema_version": "visual_primitive_ir_v1",
        "primitives": [
            {"id": "vp_1", "primitive_type": "rect", "role": "panel_border",
             "bbox": {"x": 1, "y": 1, "w": 2, "h": 1},
             "metadata": {"bbox_source_px": [10, 10, 50, 50]}},
        ],
    }
    out = tmp_path / "overlay.png"
    _draw_overlay(str(img_path), vp_ir, str(out))
    assert out.exists()
    assert out.stat().st_size > 0
