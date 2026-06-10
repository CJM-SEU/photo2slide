"""Render-back: PPTX → PDF → PNG for visual evaluation.

Requires LibreOffice (``soffice``) and a PDF→PNG converter.
Gracefully degrades if dependencies are missing.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _find_soffice() -> str | None:
    return shutil.which("soffice")


def _pdf_to_png(pdf_path: Path, output_png: Path) -> bool:
    """Convert first page of PDF to PNG.  Returns True on success."""
    # Try pdftoppm first
    ppm = shutil.which("pdftoppm")
    if ppm:
        try:
            subprocess.run(
                [ppm, "-png", "-singlefile", "-r", "150",
                 str(pdf_path), str(output_png.with_suffix(""))],
                check=True, capture_output=True, timeout=60,
            )
            # pdftoppm -singlefile outputs <prefix>.png directly;
            # without -singlefile it outputs <prefix>-1.png.
            # Try both and glob as fallback.
            if output_png.exists():
                return True
            generated = output_png.with_name(output_png.stem + "-1.png")
            if generated.exists():
                generated.rename(output_png)
                return True
            candidates = sorted(output_png.parent.glob(output_png.stem + "*.png"))
            if candidates:
                candidates[0].rename(output_png)
                return True
        except Exception:
            pass

    # Try pymupdf (fitz)
    try:
        import fitz
        doc = fitz.open(str(pdf_path))
        page = doc[0]
        pix = page.get_pixmap(dpi=150)
        pix.save(str(output_png))
        doc.close()
        return True
    except ImportError:
        pass

    # Try PIL + pdf2image
    try:
        from pdf2image import convert_from_path
        images = convert_from_path(str(pdf_path), dpi=150, first_page=1, last_page=1)
        if images:
            images[0].save(str(output_png), "PNG")
            return True
    except ImportError:
        pass

    return False


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def render_pptx_to_png(
    pptx_path: Path,
    output_png: Path,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Convert a PPTX file to a PNG image.

    Returns a status dict::

        {"ok": bool, "png_path": str, "error": str | None}
    """
    result: dict[str, Any] = {
        "ok": False,
        "png_path": str(output_png),
        "error": None,
    }

    if not pptx_path.exists():
        result["error"] = f"PPTX not found: {pptx_path}"
        return result

    soffice = _find_soffice()
    if not soffice:
        result["error"] = (
            "LibreOffice (soffice) not found. "
            "Install LibreOffice to enable PPTX→PNG render-back."
        )
        logger.warning("[render-back] %s", result["error"])
        return result

    wd = work_dir or Path(tempfile.mkdtemp(prefix="p2s_render_"))
    wd.mkdir(parents=True, exist_ok=True)

    try:
        # Step 1: PPTX → PDF via LibreOffice
        subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(wd),
             str(pptx_path)],
            check=True, capture_output=True, timeout=120,
        )
        pdf_path = wd / pptx_path.with_suffix(".pdf").name
        if not pdf_path.exists():
            result["error"] = "PDF conversion produced no output"
            return result

        # Step 2: PDF → PNG
        output_png.parent.mkdir(parents=True, exist_ok=True)
        success = _pdf_to_png(pdf_path, output_png)

        if success and output_png.exists():
            result["ok"] = True
            logger.info("[render-back] wrote: %s", output_png)
        else:
            result["error"] = (
                "PDF→PNG conversion failed. Install pdftoppm, pymupdf, "
                "or pdf2image for this step."
            )
    except subprocess.TimeoutExpired:
        result["error"] = "LibreOffice timed out"
    except Exception as exc:
        result["error"] = str(exc)
        logger.warning("[render-back] %s", exc)

    return result
