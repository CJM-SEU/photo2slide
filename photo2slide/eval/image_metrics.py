"""Image metrics — MSE, MAE, PSNR, simple SSIM, edge similarity.

Relies only on PIL / numpy.  Gracefully degrades if numpy is missing.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False
    np = None  # type: ignore


def load_image_rgb(path: Path) -> Image.Image:
    return Image.open(path).convert("RGB")


def resize_to_match(a: Image.Image, b: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Resize *b* to match *a* dimensions (or vice versa if a is smaller)."""
    aw, ah = a.size
    bw, bh = b.size
    if (aw, ah) != (bw, bh):
        b = b.resize((aw, ah), Image.LANCZOS)
    return a, b


# ---------------------------------------------------------------------------
# Metric functions  (all return None on failure)
# ---------------------------------------------------------------------------


def compute_mse(a: Image.Image, b: Image.Image) -> float | None:
    if not HAS_NUMPY:
        return None
    a_arr = np.asarray(a, dtype=np.float64) / 255.0
    b_arr = np.asarray(b, dtype=np.float64) / 255.0
    return float(((a_arr - b_arr) ** 2).mean())


def compute_mae(a: Image.Image, b: Image.Image) -> float | None:
    if not HAS_NUMPY:
        return None
    a_arr = np.asarray(a, dtype=np.float64) / 255.0
    b_arr = np.asarray(b, dtype=np.float64) / 255.0
    return float(np.abs(a_arr - b_arr).mean())


def compute_psnr(a: Image.Image, b: Image.Image) -> float | None:
    mse = compute_mse(a, b)
    if mse is None or mse == 0.0:
        return float("inf") if mse == 0.0 else None
    return float(10.0 * np.log10(1.0 / mse) if HAS_NUMPY else 0.0)


def compute_simple_ssim(
    a: Image.Image, b: Image.Image,
    k1: float = 0.01, k2: float = 0.03, L: float = 1.0,
) -> float | None:
    """Simplified SSIM — does not use Gaussian windows, just pixel-wise mean/var/std.

    Matches the structural-similarity formula conceptually, not numerically,
    so it's *diagnostic* not benchmark-grade.
    """
    if not HAS_NUMPY:
        return None
    a_arr = np.asarray(a, dtype=np.float64) / 255.0
    b_arr = np.asarray(b, dtype=np.float64) / 255.0

    mu_a = a_arr.mean()
    mu_b = b_arr.mean()
    var_a = a_arr.var()
    var_b = b_arr.var()
    cov_ab = ((a_arr - mu_a) * (b_arr - mu_b)).mean()

    c1 = (k1 * L) ** 2
    c2 = (k2 * L) ** 2

    num = (2 * mu_a * mu_b + c1) * (2 * cov_ab + c2)
    den = (mu_a**2 + mu_b**2 + c1) * (var_a + var_b + c2)
    return float(num / den) if den > 0 else 0.0


def compute_edge_similarity(a: Image.Image, b: Image.Image) -> float | None:
    """Edge-map cosine similarity using simple Sobel-like gradient magnitude."""
    if not HAS_NUMPY:
        return None
    a_gray = np.asarray(a.convert("L"), dtype=np.float64)
    b_gray = np.asarray(b.convert("L"), dtype=np.float64)

    def _edge_map(arr: np.ndarray) -> np.ndarray:
        gx = np.diff(arr, axis=1, prepend=arr[:, :1])
        gy = np.diff(arr, axis=0, prepend=arr[:1, :])
        return np.sqrt(gx**2 + gy**2).flatten()

    ea = _edge_map(a_gray)
    eb = _edge_map(b_gray)
    ea_norm = ea / (np.linalg.norm(ea) + 1e-9)
    eb_norm = eb / (np.linalg.norm(eb) + 1e-9)
    return float(np.dot(ea_norm, eb_norm))


# ---------------------------------------------------------------------------
# Convenience wrapper
# ---------------------------------------------------------------------------


def compute_all_metrics(original: Path, rendered: Path) -> dict[str, Any]:
    """Return a dict of all available metrics, or ``None`` entries on failure."""
    result: dict[str, Any] = {"ok": True, "errors": []}

    if not original.exists():
        result["ok"] = False
        result["errors"].append("original image not found")
        return result
    if not rendered.exists():
        result["ok"] = False
        result["errors"].append("rendered image not found")
        return result

    try:
        a = load_image_rgb(original)
        b = load_image_rgb(rendered)
        a, b = resize_to_match(a, b)

        result["mse"] = compute_mse(a, b)
        result["mae"] = compute_mae(a, b)
        result["psnr"] = compute_psnr(a, b)
        result["simple_ssim"] = compute_simple_ssim(a, b)
        result["edge_similarity"] = compute_edge_similarity(a, b)

        for k in ("mse", "mae", "psnr", "simple_ssim", "edge_similarity"):
            if result.get(k) is not None:
                result[k] = round(result[k], 4)

        result["images_match_size"] = a.size == b.size
    except Exception as exc:
        logger.warning("[metrics] computation failed: %s", exc)
        result["ok"] = False
        result["errors"].append(str(exc))

    return result
