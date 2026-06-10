"""Step 2: Compute content bbox from filtered regions, crop to content."""

from __future__ import annotations

from typing import Any


def compute_content_bbox(
    regions: list[dict[str, Any]],
    *,
    page_size: list[float],
    include_policy: str = "kept_render_candidates",
    padding_ratio: float = 0.02,
) -> dict[str, Any]:
    """Return the raw internal bbox info from union of kept regions."""
    pw, ph = float(page_size[0]), float(page_size[1])

    candidates = [r for r in regions if r.get("phase2", {}).get("filter_action") == "keep"]
    if not candidates:
        candidates = regions

    if not candidates:
        return {
            "x0": 0.0, "y0": 0.0, "x1": pw, "y1": ph,
            "cropped": False,
        }

    x0 = min(r["bbox_px"][0] for r in candidates)
    y0 = min(r["bbox_px"][1] for r in candidates)
    x1 = max(r["bbox_px"][2] for r in candidates)
    y1 = max(r["bbox_px"][3] for r in candidates)

    pad_x = (x1 - x0) * padding_ratio
    pad_y = (y1 - y0) * padding_ratio
    x0 = max(0.0, x0 - pad_x)
    y0 = max(0.0, y0 - pad_y)
    x1 = min(pw, x1 + pad_x)
    y1 = min(ph, y1 + pad_y)

    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "cropped": True}


def build_crop_info(
    *,
    crop_to_content: bool,
    page_size: list[float],
    content_bbox_mineru: list[float],
    padding_ratio: float,
    slide_width: float,
    slide_height: float,
    aspect_ratio_label: str = "16:9",
) -> dict[str, Any]:
    """Build the unified ``03_crop_info.json`` dict from a content bbox.

    All derived fields (width / height / aspect_ratio) are computed from
    *content_bbox_mineru* consistently, whether or not cropping is enabled.
    """
    pw, ph = float(page_size[0]), float(page_size[1])
    x0, y0, x1, y1 = [float(v) for v in content_bbox_mineru]

    if not crop_to_content:
        x0, y0, x1, y1 = 0.0, 0.0, pw, ph

    cw = x1 - x0
    ch = y1 - y0

    return {
        "crop_to_content": crop_to_content,
        "page_size": [pw, ph],
        "content_bbox_mineru": [x0, y0, x1, y1],
        "padding_ratio": padding_ratio,
        "content_width": cw,
        "content_height": ch,
        "content_aspect_ratio": cw / ch if ch > 0 else 1.0,
        "target_slide": {
            "width": slide_width,
            "height": slide_height,
            "aspect_ratio": aspect_ratio_label,
        },
    }


def apply_crop_norm(
    regions: list[dict[str, Any]],
    content_bbox_mineru: list[float],
) -> list[dict[str, Any]]:
    """Add ``bbox_crop_norm`` to each region (normalised within content_bbox)."""
    cx0, cy0, cx1, cy1 = [float(v) for v in content_bbox_mineru]
    cw = cx1 - cx0
    ch = cy1 - cy0

    result: list[dict[str, Any]] = []
    for r in regions:
        bbox = r.get("bbox_px")
        if not bbox or len(bbox) != 4:
            result.append(r)
            continue

        x0, y0, x1, y1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
        norm_x = (x0 - cx0) / cw if cw > 0 else 0.0
        norm_y = (y0 - cy0) / ch if ch > 0 else 0.0
        norm_w = (x1 - x0) / cw if cw > 0 else 1.0
        norm_h = (y1 - y0) / ch if ch > 0 else 1.0

        r_copy = dict(r)
        r_copy["bbox_crop_norm"] = {
            "x": max(0.0, norm_x),
            "y": max(0.0, norm_y),
            "w": max(0.0, norm_w),
            "h": max(0.0, norm_h),
        }
        result.append(r_copy)

    return result
