"""Basic layout evaluation stubs for Phase 3 output.

Full scoring will be implemented post-freeze.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def placeholder_layout_score(
    pptx_path: Path,
    slide_ir_path: Path,
) -> dict[str, Any]:
    """Stub: returns a placeholder layout score dict."""
    return {
        "score": None,
        "version": "stub",
        "note": "Layout scoring not yet implemented.",
        "pptx": str(pptx_path),
        "slide_ir": str(slide_ir_path),
    }
