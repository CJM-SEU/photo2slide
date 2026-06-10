"""Tests for visual_diff and side_by_side."""

from pathlib import Path
from PIL import Image

from photo2slide.eval.visual_diff import create_visual_diff
from photo2slide.debug.side_by_side import create_side_by_side


def test_visual_diff_output(tmp_path: Path):
    a = tmp_path / "a.png"
    b = tmp_path / "b.png"
    Image.new("RGB", (100, 100), (255, 0, 0)).save(a)
    Image.new("RGB", (100, 100), (0, 255, 0)).save(b)
    out = tmp_path / "diff.png"

    r = create_visual_diff(a, b, out)
    assert r["ok"] is True
    assert out.exists() and out.stat().st_size > 0


def test_side_by_side_output(tmp_path: Path):
    a = tmp_path / "a.png"
    b = tmp_path / "b.png"
    Image.new("RGB", (200, 150), (255, 255, 255)).save(a)
    Image.new("RGB", (200, 150), (0, 0, 0)).save(b)
    out = tmp_path / "sbs.png"

    r = create_side_by_side(a, b, out, target_height=100)
    assert r["ok"] is True
    assert out.exists() and out.stat().st_size > 0
