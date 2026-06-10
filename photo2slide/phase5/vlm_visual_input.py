"""Phase 5A-2V: Prepare normalized 1280×720 slide image for VLM input.

Takes a source photo + SlideIR + crop info and produces a fixed-size
16:9 image that maps 1:1 to the slide-inch coordinate space.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

SLIDE_W, SLIDE_H = 1280, 720  # fixed output size
ASPECT = 16.0 / 9.0


def _try_load_font(size: int = 9) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in ["/System/Library/Fonts/Helvetica.ttc"]:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def prepare_vlm_input_image(
    input_image_path: str | Path,
    slide_ir: dict[str, Any],
    crop_info: dict[str, Any] | None = None,
    *,
    output_width: int = SLIDE_W,
    output_height: int = SLIDE_H,
) -> tuple[Image.Image, dict[str, Any]]:
    """Prepare a normalized 1280×720 slide image for VLM consumption.

    Returns ``(image, report)``.
    """
    img_path = Path(input_image_path)
    report: dict[str, Any] = {
        "ok": True,
        "input_image": str(img_path),
        "output_size": [output_width, output_height],
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "warnings": [],
    }

    if not img_path.exists():
        report["ok"] = False
        report["error"] = "input image not found"
        return Image.new("RGB", (output_width, output_height), color="white"), report

    # Load source image
    source = Image.open(img_path).convert("RGB")
    src_w, src_h = source.size
    report["input_image_size"] = [src_w, src_h]

    slide = slide_ir.get("slide", {})
    slide_w = float(slide.get("width", 13.333333))
    slide_h = float(slide.get("height", 7.5))
    report["slide_size"] = {"width": slide_w, "height": slide_h, "unit": "inch"}

    # Apply content-crop + contain-fit mapping if crop_info is available
    if crop_info and crop_info.get("crop_to_content"):
        cb = crop_info.get("content_bbox_mineru")
        page_sz = crop_info.get("page_size")
        if cb and len(cb) == 4 and page_sz and len(page_sz) == 2:
            cx0, cy0, cx1, cy1 = [float(v) for v in cb]
            pw, ph = float(page_sz[0]), float(page_sz[1])
            cw, ch = cx1 - cx0, cy1 - cy0
            report["mapping_source"] = "phase2_crop_info"
            report["mapping"] = {
                "page_size": [pw, ph],
                "content_bbox_mineru": [cx0, cy0, cx1, cy1],
                "content_width": cw, "content_height": ch,
            }

            if cw > 0 and ch > 0:
                # Scale content to fill the output image (contain = letterbox)
                scale = min(output_width / cw, output_height / ch)
                mapped_cw = cw * scale
                mapped_ch = ch * scale
                ox = (output_width - mapped_cw) / 2.0
                oy = (output_height - mapped_ch) / 2.0

                # Crop from source: content region maps to page coords
                crop_x0 = int(cx0 / pw * src_w)
                crop_y0 = int(cy0 / ph * src_h)
                crop_x1 = int(cx1 / pw * src_w)
                crop_y1 = int(cy1 / ph * src_h)

                cropped = source.crop((
                    max(0, crop_x0), max(0, crop_y0),
                    min(src_w, crop_x1), min(src_h, crop_y1),
                ))
                cropped = cropped.resize(
                    (int(mapped_cw), int(mapped_ch)), Image.LANCZOS,
                )

                # Paste onto white canvas
                output = Image.new("RGB", (output_width, output_height), color="white")
                output.paste(cropped, (int(ox), int(oy)))
                return output, report

    # Fallback: contain-fit the full source image
    report["mapping_source"] = "full_image_contain"
    report["warnings"].append("crop_info not available — using full-image contain fit")
    scale = min(output_width / src_w, output_height / src_h)
    new_w, new_h = int(src_w * scale), int(src_h * scale)
    resized = source.resize((new_w, new_h), Image.LANCZOS)
    output = Image.new("RGB", (output_width, output_height), color="white")
    ox = (output_width - new_w) // 2
    oy = (output_height - new_h) // 2
    output.paste(resized, (ox, oy))

    return output, report


def draw_vlm_input_overlay(
    base_image: Image.Image,
    slide_ir: dict[str, Any],
) -> Image.Image:
    """Draw existing SlideIR text/image bboxes on the VLM input image."""
    img = base_image.copy()
    draw = ImageDraw.Draw(img)
    font = _try_load_font(8)

    elements = slide_ir.get("elements", [])
    slide = slide_ir.get("slide", {})
    sw = float(slide.get("width", 13.333333))
    sh = float(slide.get("height", 7.5))
    ow, oh = SLIDE_W, SLIDE_H
    sx, sy = ow / sw if sw > 0 else 1, oh / sh if sh > 0 else 1

    colors = {"text": (80, 200, 80), "image": (255, 180, 80)}

    for el in elements:
        bbox = el.get("bbox", {})
        if not bbox:
            continue
        x0 = max(0, int(bbox.get("x", 0) * sx))
        y0 = max(0, int(bbox.get("y", 0) * sy))
        x1 = min(ow, int((bbox.get("x", 0) + bbox.get("w", 1)) * sx))
        y1 = min(oh, int((bbox.get("y", 0) + bbox.get("h", 1)) * sy))
        if x0 >= x1 or y0 >= y1:
            continue
        color = colors.get(el.get("kind", "text"), (200, 200, 200))
        draw.rectangle([x0, y0, x1, y1], outline=color, width=1)
        label = el.get("id", "?")[:20]
        draw.text((x0, max(0, y0 - 10)), label, fill=color, font=font)

    return img
