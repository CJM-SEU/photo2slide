"""Multi-stage bbox overlay drawing for Phase 2 debug artifacts.

Produces:
- 02_bboxes_filtered.png  (filtered regions on source image)
- 03_bboxes_cropped.png   (kept regions on source image)
- 04_bboxes_merged.png    (final render regions on source image)
- 05_slide_ir_overlay.png (16:9 blank canvas with element bboxes)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

TYPE_COLORS: dict[str, tuple[int, int, int]] = {
    "title": (255, 80, 80),
    "text": (80, 200, 80),
    "list": (80, 180, 255),
    "image": (255, 180, 80),
    "caption": (200, 180, 80),
    "table": (180, 80, 255),
    "formula": (255, 80, 255),
    "header": (150, 150, 150),
    "footer": (150, 150, 150),
    "unknown": (200, 200, 200),
}
FALLBACK_COLOR = (100, 100, 255)


def _choose_color(region_type: str) -> tuple[int, int, int]:
    return TYPE_COLORS.get(region_type, FALLBACK_COLOR)


def _try_load_font(size: int = 10) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fps = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for fp in fps:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_bbox_on_image(
    img: Image.Image,
    regions: list[dict[str, Any]],
    page_size: tuple[float, float] | None = None,
    max_label_len: int = 28,
) -> Image.Image:
    src_w, src_h = img.size
    draw = ImageDraw.Draw(img)
    font = _try_load_font()

    if page_size:
        pw, ph = float(page_size[0]), float(page_size[1])
        sx = src_w / pw if pw > 0 else 1.0
        sy = src_h / ph if ph > 0 else 1.0
    else:
        sx = sy = 1.0

    for r in regions:
        bbox = r.get("bbox_px")
        if not bbox or len(bbox) != 4:
            continue
        x0 = max(0, int(bbox[0] * sx))
        y0 = max(0, int(bbox[1] * sy))
        x1 = min(src_w, int(bbox[2] * sx))
        y1 = min(src_h, int(bbox[3] * sy))
        if x0 >= x1 or y0 >= y1:
            continue

        rtype = r.get("region_type", "unknown")
        color = _choose_color(rtype)

        # Dropped regions: grey, thin, K/D prefix
        action = r.get("phase2", {}).get("filter_action", "keep")
        if action == "drop":
            color = (180, 180, 180)
            width = 1
            prefix = "D "
        else:
            width = 2
            prefix = "K "

        draw.rectangle([x0, y0, x1, y1], outline=color, width=width)
        label = f"{prefix}{r.get('id','?')} {rtype}"[:max_label_len]
        ly = max(0, y0 - 12)
        draw.text((x0, ly), label, fill=color, font=font)

    return img


# ---------------------------------------------------------------------------
# Stage overlays on source image
# ---------------------------------------------------------------------------


def draw_stage_overlay(
    source_image_path: Path,
    regions: list[dict[str, Any]],
    output_path: Path,
    page_size: tuple[float, float] | None = None,
) -> Path:
    if not source_image_path.exists():
        logger.warning("[draw-stage] source image not found: %s", source_image_path)
        return output_path
    img = Image.open(source_image_path).convert("RGB")
    img = _draw_bbox_on_image(img, regions, page_size=page_size)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)
    return output_path


# ---------------------------------------------------------------------------
# 16:9 slide overlay (blank canvas)
# ---------------------------------------------------------------------------


def draw_slide_ir_overlay(
    slide_ir_path: Path,
    output_image_path: Path,
    canvas_width: int = 1280,
    canvas_height: int = 720,
) -> Path:
    slide_ir = json.loads(slide_ir_path.read_text(encoding="utf-8"))
    slide = slide_ir.get("slide", {})
    sw = float(slide.get("width", 13.333333))
    sh = float(slide.get("height", 7.5))
    elements = slide_ir.get("elements", [])

    img = Image.new("RGB", (canvas_width, canvas_height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = _try_load_font(size=9)

    sx = canvas_width / sw if sw > 0 else 1.0
    sy = canvas_height / sh if sh > 0 else 1.0

    for el in elements:
        bbox = el.get("bbox", {})
        bx, by, bw, bh = (
            float(bbox.get("x", 0)), float(bbox.get("y", 0)),
            float(bbox.get("w", 0)), float(bbox.get("h", 0)),
        )
        x0 = max(0, int(bx * sx))
        y0 = max(0, int(by * sy))
        x1 = min(canvas_width, int((bx + bw) * sx))
        y1 = min(canvas_height, int((by + bh) * sy))
        if x0 >= x1 or y0 >= y1:
            continue

        kind = el.get("kind", "unknown")
        policy = el.get("policy", "")
        if kind == "image":
            color = (255, 180, 80)
        elif kind == "text":
            color = (80, 200, 80)
        else:
            color = FALLBACK_COLOR

        width = 2 if policy != "drop" else 1
        draw.rectangle([x0, y0, x1, y1], outline=color, width=width)
        label = f"{el.get('id','?')} {kind}"[:24]
        draw.text((x0, max(0, y0 - 11)), label, fill=color, font=font)

    output_image_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_image_path)
    logger.info("[draw-slide-ir] wrote overlay: %s (%dx%d)", output_image_path, canvas_width, canvas_height)
    return output_image_path


# ---------------------------------------------------------------------------
# Overlay on rendered PNG base  (P0-2 fix)
# ---------------------------------------------------------------------------


def draw_slide_ir_overlay_on_image(
    slide_ir_path: Path,
    background_image_path: Path,
    output_image_path: Path,
    max_label_len: int = 24,
) -> Path:
    """Draw SlideIR element bboxes on top of *background_image_path*.

    If *background_image_path* does not exist, fall back to a blank
    16:9 canvas.
    """
    slide_ir = json.loads(slide_ir_path.read_text(encoding="utf-8"))
    slide = slide_ir.get("slide", {})
    sw = float(slide.get("width", 13.333333))
    sh = float(slide.get("height", 7.5))
    elements = slide_ir.get("elements", [])
    font = _try_load_font(size=9)

    if background_image_path.exists():
        img = Image.open(background_image_path).convert("RGB")
        canvas_w, canvas_h = img.size
        base = "rendered_png"
    else:
        fallback_w, fallback_h = 1280, 720
        img = Image.new("RGB", (fallback_w, fallback_h), color=(255, 255, 255))
        canvas_w, canvas_h = fallback_w, fallback_h
        base = "blank_canvas"

    draw = ImageDraw.Draw(img)
    sx = canvas_w / sw if sw > 0 else 1.0
    sy = canvas_h / sh if sh > 0 else 1.0

    for el in elements:
        bbox = el.get("bbox", {})
        bx, by, bw, bh = (
            float(bbox.get("x", 0)), float(bbox.get("y", 0)),
            float(bbox.get("w", 0)), float(bbox.get("h", 0)),
        )
        x0 = max(0, int(bx * sx))
        y0 = max(0, int(by * sy))
        x1 = min(canvas_w, int((bx + bw) * sx))
        y1 = min(canvas_h, int((by + bh) * sy))
        if x0 >= x1 or y0 >= y1:
            continue

        kind = el.get("kind", "unknown")
        if kind == "image":
            color = (255, 180, 80)
        elif kind == "text":
            color = (80, 200, 80)
        else:
            color = FALLBACK_COLOR

        draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
        label = f"{el.get('id','?')} {kind}"[:max_label_len]
        draw.text((x0, max(0, y0 - 11)), label, fill=color, font=font)

    output_image_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_image_path)
    logger.info("[draw-slide-ir] wrote overlay on %s: %s (%dx%d)",
                base, output_image_path, canvas_w, canvas_h)
    return output_image_path
