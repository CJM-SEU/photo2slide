"""Basic visual evaluation stubs for Phase 3 render-back output.

Full scoring will be implemented post-freeze.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def placeholder_score(
    rendered_png: Path,
    slide_ir_path: Path,
) -> dict[str, Any]:
    """Stub: returns a placeholder score dict.

    Future implementation will compare rendered PPTX PNG against
    the original source image or an expected overlay.
    """
    return {
        "score": None,
        "version": "stub",
        "note": "Visual scoring not yet implemented — render-back image exists for manual inspection.",
        "rendered_png": str(rendered_png) if rendered_png.exists() else None,
        "slide_ir": str(slide_ir_path),
    }
