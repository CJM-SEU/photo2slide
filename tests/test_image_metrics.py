"""Tests for image_metrics."""

from pathlib import Path
from PIL import Image
import numpy as np

from photo2slide.eval.image_metrics import (
    compute_mse, compute_mae, compute_psnr, compute_simple_ssim,
    compute_edge_similarity, compute_all_metrics, resize_to_match,
)


def test_mse_same_image():
    a = Image.new("RGB", (100, 100), color=(128, 128, 128))
    b = Image.new("RGB", (100, 100), color=(128, 128, 128))
    m = compute_mse(a, b)
    assert m is not None
    assert abs(m) < 0.01


def test_mse_different():
    a = Image.new("RGB", (100, 100), color=(0, 0, 0))
    b = Image.new("RGB", (100, 100), color=(255, 255, 255))
    m = compute_mse(a, b)
    assert m is not None
    assert m > 0.5


def test_mae_same():
    a = Image.new("RGB", (50, 50), color=(100, 100, 100))
    b = Image.new("RGB", (50, 50), color=(100, 100, 100))
    m = compute_mae(a, b)
    assert m is not None and abs(m) < 0.01


def test_psnr_inf():
    a = Image.new("RGB", (50, 50), color=(128, 128, 128))
    b = Image.new("RGB", (50, 50), color=(128, 128, 128))
    p = compute_psnr(a, b)
    assert p is not None and p > 50


def test_simple_ssim_same():
    a = Image.new("RGB", (100, 100), color=(200, 0, 0))
    b = Image.new("RGB", (100, 100), color=(200, 0, 0))
    s = compute_simple_ssim(a, b)
    assert s is not None and abs(s - 1.0) < 0.1


def test_edge_similarity_same():
    # Use images with actual edges (gradient), not flat color
    a = Image.new("RGB", (80, 80), color=(0, 128, 0))
    # Draw a rectangle to create edges
    from PIL import ImageDraw
    draw = ImageDraw.Draw(a)
    draw.rectangle([10, 10, 70, 70], fill=(255, 0, 0), outline=(0, 0, 255), width=2)
    b = a.copy()
    e = compute_edge_similarity(a, b)
    assert e is not None and abs(e - 1.0) < 0.1


def test_resize_to_match():
    a = Image.new("RGB", (200, 100))
    b = Image.new("RGB", (400, 300))
    aa, bb = resize_to_match(a, b)
    assert aa.size == bb.size


def test_compute_all_metrics(tmp_path: Path):
    a_path = tmp_path / "a.jpg"
    b_path = tmp_path / "b.jpg"
    Image.new("RGB", (100, 100), (255, 255, 255)).save(a_path)
    Image.new("RGB", (100, 100), (255, 255, 255)).save(b_path)

    r = compute_all_metrics(a_path, b_path)
    assert r["ok"] is True
    assert r["mse"] is not None and abs(r["mse"]) < 0.01


def test_compute_all_metrics_missing():
    r = compute_all_metrics(Path("/nonexistent/a.jpg"), Path("/nonexistent/b.jpg"))
    assert r["ok"] is False
