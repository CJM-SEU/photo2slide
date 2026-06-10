"""Step 3: Coordinate mapper — MinerU page coordinates → 16:9 slide inch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class SlideMappingConfig:
    slide_width: float = 13.333333
    slide_height: float = 7.5
    fit_mode: str = "contain"
    preserve_aspect: bool = True
    align_x: str = "center"
    align_y: str = "center"


def map_bbox_to_slide(
    bbox_mineru: list[float],
    content_bbox_mineru: list[float],
    slide_width: float,
    slide_height: float,
    fit_mode: str = "contain",
) -> dict[str, float]:
    """Map a MinerU-page bbox to 16:9 slide inch coordinates.

    Strategy (contain):
    1. Subtract content_bbox origin → crop-local coords
    2. Compute scale = min(slide_w / content_w, slide_h / content_h)
    3. Centre the scaled content on the slide
    4. Map bbox positions using that scale + offset
    """
    cx0, cy0, cx1, cy1 = [float(v) for v in content_bbox_mineru]
    cw = cx1 - cx0
    ch = cy1 - cy0

    if cw <= 0 or ch <= 0:
        return {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0}

    x0, y0, x1, y1 = [float(v) for v in bbox_mineru]
    bw = x1 - x0
    bh = y1 - y0

    if fit_mode == "contain":
        scale = min(slide_width / cw, slide_height / ch)
    elif fit_mode == "fill":
        scale = max(slide_width / cw, slide_height / ch)
    else:
        scale = min(slide_width / cw, slide_height / ch)

    mapped_cw = cw * scale
    mapped_ch = ch * scale
    offset_x = (slide_width - mapped_cw) / 2.0
    offset_y = (slide_height - mapped_ch) / 2.0

    slide_x = offset_x + (x0 - cx0) * scale
    slide_y = offset_y + (y0 - cy0) * scale
    slide_w = bw * scale
    slide_h = bh * scale

    return {"x": slide_x, "y": slide_y, "w": slide_w, "h": slide_h}


def map_all_regions(
    regions: list[dict[str, Any]],
    content_bbox_mineru: list[float],
    slide_width: float,
    slide_height: float,
    fit_mode: str = "contain",
) -> list[dict[str, Any]]:
    """Add ``bbox_slide`` to every region."""
    result: list[dict[str, Any]] = []
    for r in regions:
        bbox = r.get("bbox_px")
        r_copy = dict(r)
        if bbox and len(bbox) == 4:
            r_copy["bbox_slide"] = map_bbox_to_slide(
                bbox, content_bbox_mineru, slide_width, slide_height, fit_mode,
            )
        else:
            r_copy["bbox_slide"] = {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0}
        result.append(r_copy)
    return result
