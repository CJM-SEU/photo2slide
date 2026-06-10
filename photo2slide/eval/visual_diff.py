"""Visual diff — absolute-difference heatmap between original and rendered."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def create_visual_diff(
    original_path: Path,
    rendered_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    """Create an abs-diff heatmap image.

    Returns a status dict with ``ok``, ``path``, and dimensions.
    """
    if not original_path.exists():
        return {"ok": False, "path": str(output_path), "error": "original not found"}
    if not rendered_path.exists():
        return {"ok": False, "path": str(output_path), "error": "rendered not found"}

    a = Image.open(original_path).convert("RGB")
    b = Image.open(rendered_path).convert("RGB")

    # Resize to match smaller dimension
    w = min(a.width, b.width)
    h = min(a.height, b.height)
    a = a.resize((w, h), Image.LANCZOS)
    b = b.resize((w, h), Image.LANCZOS)

    a_arr = np.asarray(a, dtype=np.float64)
    b_arr = np.asarray(b, dtype=np.float64)
    diff = np.abs(a_arr - b_arr)
    # Scale for visibility
    diff_vis = (diff * 3.0).clip(0, 255).astype(np.uint8)

    out_img = Image.fromarray(diff_vis)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out_img.save(output_path)

    return {"ok": True, "path": str(output_path), "width": w, "height": h}
