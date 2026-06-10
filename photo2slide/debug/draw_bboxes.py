"""Draw region bounding-box overlays on source images for visual debugging.

Supports coordinate-space scaling: MinerU layout bboxes are stored in
MinerU ``page_size`` coordinates, not source-image pixels.  Pass
*page_size* to scale bboxes to the source image dimensions.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

# Colour palette for region types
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
    font_paths = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for fp in font_paths:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def draw_region_bboxes(
    source_image_path: Path,
    regions_path: Path,
    output_image_path: Path,
    page_size: tuple[float, float] | None = None,
    max_label_len: int = 32,
) -> Path:
    """Draw every region's bbox as an overlay on *source_image_path*.

    Parameters
    ----------
    source_image_path:
        Path to the original input image.
    regions_path:
        Path to a JSON file containing a list of region dicts.
    output_image_path:
        Where to write the resulting PNG.
    page_size:
        If given, ``(page_w, page_h)`` — the MinerU layout page dimensions.
        Region ``bbox_px`` values are scaled by
        ``source_w / page_w`` and ``source_h / page_h`` to map from
        MinerU page coordinates to source image pixels.
    max_label_len:
        Maximum characters for region-type label text.
    """
    import json as _json

    if not source_image_path.exists():
        logger.warning("[draw-bboxes] source image not found: %s", source_image_path)
        return output_image_path

    regions = _json.loads(regions_path.read_text(encoding="utf-8"))

    img = Image.open(source_image_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    font = _try_load_font()
    src_w, src_h = img.size

    # Compute scale factors
    if page_size is not None:
        pw, ph = float(page_size[0]), float(page_size[1])
        scale_x = src_w / pw if pw > 0 else 1.0
        scale_y = src_h / ph if ph > 0 else 1.0
    else:
        scale_x = 1.0
        scale_y = 1.0

    for region in regions:
        bbox = region.get("bbox_px")
        if not bbox or len(bbox) != 4:
            continue

        # Scale from MinerU page coordinates → source image pixels
        x0 = max(0, int(bbox[0] * scale_x))
        y0 = max(0, int(bbox[1] * scale_y))
        x1 = min(src_w, int(bbox[2] * scale_x))
        y1 = min(src_h, int(bbox[3] * scale_y))

        if x0 >= x1 or y0 >= y1:
            logger.warning(
                "[draw-bboxes] region %s collapsed bbox after scale: %r → %r",
                region.get("id"), bbox, [x0, y0, x1, y1],
            )
            continue

        rtype = region.get("region_type", "unknown")
        color = _choose_color(rtype)

        # Draw rectangle
        draw.rectangle([x0, y0, x1, y1], outline=color, width=2)

        # Label
        rid = region.get("id", "?")
        stype = region.get("source_type", "?")
        label = f"{rid} {rtype}/{stype}"[:max_label_len]

        label_y = max(0, y0 - 12)
        draw.text((x0, label_y), label, fill=color, font=font)

    output_image_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_image_path)
    logger.info("[draw-bboxes] wrote overlay: %s (%dx%d)", output_image_path, src_w, src_h)
    return output_image_path
