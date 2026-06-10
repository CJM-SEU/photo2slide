"""Phase 5A-2: CV-based visual primitive detector.

Detects simple visual structures (rect borders, filled blocks, lines,
ellipse markers) from a source image and outputs VisualPrimitiveIR
compatible with Phase 5A-1 merge + render pipeline.

All coordinates are mapped from source pixel space to slide-inch space
using the crop info and slide dimensions from Phase 2.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

VISUAL_PRIMITIVE_SCHEMA = "visual_primitive_ir_v1"

# Default detection config
DEFAULT_CONFIG = {
    "min_confidence": 0.45,
    "min_rect_area_ratio": 0.003,
    "max_rect_area_ratio": 0.65,
    "min_line_length_px": 60,
    "max_lines_to_keep": 30,
    "angle_tolerance_deg": 3,
    "min_marker_area_px": 40,
    "max_marker_area_px": 3000,
    "ellipse_circularity": 0.60,
    "iou_threshold": 0.75,
    "filled_rect_max_std": 15,
    "detect_rects": True,
    "detect_lines": True,
    "detect_ellipses": True,
    "detect_filled_rects": True,
    "min_width_px": 15,
    "min_height_px": 10,
    "max_rects_to_keep": 30,
    "max_ellipses_to_keep": 10,
}


# ---------------------------------------------------------------------------
# Coordinate mapping: source px → slide inch
# ---------------------------------------------------------------------------


def _build_px_to_slide_mapping(
    source_w: float, source_h: float,
    page_w: float, page_h: float,
    content_bbox_mineru: list[float] | None,
    slide_w: float, slide_h: float,
) -> dict[str, Any] | None:
    """Build mapping parameters from source pixel → slide inch.

    Chain: source_px → page_px → page_content_offset → slide_inch
    """
    if page_w <= 0 or page_h <= 0:
        return None
    if content_bbox_mineru is None or len(content_bbox_mineru) < 4:
        return None

    px_to_page_x = page_w / source_w if source_w > 0 else 1.0
    px_to_page_y = page_h / source_h if source_h > 0 else 1.0

    cx0, cy0, cx1, cy1 = [float(v) for v in content_bbox_mineru]
    cw = cx1 - cx0; ch = cy1 - cy0
    if cw <= 0 or ch <= 0:
        return None

    # contain scale from content → slide
    scale = min(slide_w / cw, slide_h / ch)
    mapped_cw = cw * scale; mapped_ch = ch * scale
    offset_x = (slide_w - mapped_cw) / 2.0
    offset_y = (slide_h - mapped_ch) / 2.0

    return {
        "source_w": source_w, "source_h": source_h,
        "page_w": page_w, "page_h": page_h,
        "px_to_page_x": px_to_page_x, "px_to_page_y": px_to_page_y,
        "content_bbox_mineru": content_bbox_mineru,
        "slide_w": slide_w, "slide_h": slide_h,
        "scale": scale, "offset_x": offset_x, "offset_y": offset_y,
    }


def source_px_bbox_to_slide_bbox(
    bbox_px: list[float],
    mapping: dict[str, Any] | None,
) -> dict[str, float] | None:
    """Map [x0, y0, x1, y1] in source px → slide-inch bbox {x, y, w, h}."""
    if mapping is None:
        return None
    x0, y0, x1, y1 = [float(v) for v in bbox_px]
    bw, bh = x1 - x0, y1 - y0

    # Source px → page
    px0 = x0 * mapping["px_to_page_x"]
    py0 = y0 * mapping["px_to_page_y"]
    pxx = px0 - float(mapping["content_bbox_mineru"][0])
    pxy = py0 - float(mapping["content_bbox_mineru"][1])
    pw = bw * mapping["px_to_page_x"]
    ph = bh * mapping["px_to_page_y"]

    sx = mapping["offset_x"] + pxx * mapping["scale"]
    sy = mapping["offset_y"] + pxy * mapping["scale"]
    sw = pw * mapping["scale"]
    sh = ph * mapping["scale"]

    return {"x": max(0.0, round(sx, 4)),
            "y": max(0.0, round(sy, 4)),
            "w": max(0.0, round(sw, 4)),
            "h": max(0.0, round(sh, 4))}


def source_px_point_to_slide_point(
    x: float, y: float, mapping: dict[str, Any] | None,
) -> dict[str, float] | None:
    """Map a point from source px → slide inch."""
    if mapping is None:
        return None
    px_ = x * mapping["px_to_page_x"]
    py_ = y * mapping["px_to_page_y"]
    pcx = px_ - float(mapping["content_bbox_mineru"][0])
    pcy = py_ - float(mapping["content_bbox_mineru"][1])
    return {
        "x": mapping["offset_x"] + pcx * mapping["scale"],
        "y": mapping["offset_y"] + pcy * mapping["scale"],
    }


# ---------------------------------------------------------------------------
# Geometry / filter helpers
# ---------------------------------------------------------------------------


def _bbox_iou(a: dict[str, float], b: dict[str, float]) -> float:
    ax, ay, aw, ah = a["x"], a["y"], a["w"], a["h"]
    bx, by, bw, bh = b["x"], b["y"], b["w"], b["h"]
    ax2, ay2 = ax + aw, ay + ah
    bx2, by2 = bx + bw, by + bh
    ix, iy = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix or iy2 <= iy:
        return 0.0
    inter = (ix2 - ix) * (iy2 - iy)
    area_a = max(aw * ah, 1e-9)
    area_b = max(bw * bh, 1e-9)
    return inter / (area_a + area_b - inter)


def _bbox_area(bbox: dict[str, float]) -> float:
    return max(bbox["w"] * bbox["h"], 0.0)


def _deduplicate_primitives(prims: list[dict], iou_threshold: float = 0.75) -> list[dict]:
    kept: list[dict] = []
    sorted_p = sorted(prims, key=lambda p: p.get("confidence", 0.5), reverse=True)
    for p in sorted_p:
        dup = False
        for k in kept:
            if p["primitive_type"] != k["primitive_type"]:
                continue
            if "bbox" in p and "bbox" in k:
                if _bbox_iou(p["bbox"], k["bbox"]) > iou_threshold:
                    dup = True
                    break
            elif p["primitive_type"] == "line":
                # For lines, check overlap of line segments
                if (_line_overlap(p, k)) > 0.8:
                    dup = True
                    break
        if not dup:
            kept.append(p)
    return kept


def _line_overlap(a: dict, b: dict) -> float:
    """Rough overlap ratio for line segments (1.0 = identical)."""
    as_ = a.get("start", {}); ae = a.get("end", {})
    bs = b.get("start", {}); be = b.get("end", {})
    ax1, ay1 = as_.get("x", 0), as_.get("y", 0)
    ax2, ay2 = ae.get("x", 0), ae.get("y", 0)
    bx1, by1 = bs.get("x", 0), bs.get("y", 0)
    bx2, by2 = be.get("x", 0), be.get("y", 0)
    alen = np.sqrt((ax2-ax1)**2 + (ay2-ay1)**2) + 1e-9
    blen = np.sqrt((bx2-bx1)**2 + (by2-by1)**2) + 1e-9
    # Check if lines are roughly parallel
    da = (ax2-ax1, ay2-ay1); db = (bx2-bx1, by2-by1)
    cross = abs(da[0]*db[1] - da[1]*db[0])
    dot = da[0]*db[0] + da[1]*db[1]
    if cross / (alen*blen + 1e-9) > 0.1:
        return 0.0
    # Project and check overlap
    mid_a = ((ax1+ax2)/2, (ay1+ay2)/2)
    mid_b = ((bx1+bx2)/2, (by1+by2)/2)
    dist = np.sqrt((mid_a[0]-mid_b[0])**2 + (mid_a[1]-mid_b[1])**2)
    max_len = max(alen, blen)
    return max(0.0, 1.0 - dist / (max_len * 0.5 + 1e-9))


# ---------------------------------------------------------------------------
# Detection helpers
# ---------------------------------------------------------------------------


def _estimate_rect_line_color(
    img_rgb: np.ndarray, x0: int, y0: int, x1: int, y1: int, border: int = 3,
) -> str:
    """Sample the border pixels of a rect and return the median colour as hex."""
    h, w = img_rgb.shape[:2]
    x0c, y0c = max(0, x0), max(0, y0)
    x1c, y1c = min(w, x1), min(h, y1)
    samples = []
    if x1c > x0c and y1c > y0c:
        # top and bottom edges
        top = img_rgb[max(0,y0c):min(h,y0c+border), x0c:x1c]
        bottom = img_rgb[max(0,y1c-border):min(h,y1c), x0c:x1c]
        left = img_rgb[y0c:y1c, max(0,x0c):min(w,x0c+border)]
        right = img_rgb[y0c:y1c, max(0,x1c-border):min(w,x1c)]
        for edge in (top, bottom, left, right):
            if edge.size > 0:
                samples.append(edge.reshape(-1, 3))
    if not samples:
        return "#666666"
    all_pix = np.concatenate(samples)
    median = np.median(all_pix, axis=0)
    return "#{:02X}{:02X}{:02X}".format(int(median[0]), int(median[1]), int(median[2]))


def _estimate_fill_color(img_rgb: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> str | None:
    """Estimate fill color from interior pixels."""
    h, w = img_rgb.shape[:2]
    margin = 4
    cx0, cy0 = max(0, x0+margin), max(0, y0+margin)
    cx1, cy1 = min(w-1, x1-margin), min(h-1, y1-margin)
    if cx1 <= cx0 or cy1 <= cy0:
        return None
    crop = img_rgb[cy0:cy1, cx0:cx1]
    # Check colour uniformity
    std = float(np.std(crop.reshape(-1, 3), axis=0).mean())
    if std > DEFAULT_CONFIG["filled_rect_max_std"]:
        return None
    mean = np.mean(crop.reshape(-1, 3), axis=0)
    return "#{:02X}{:02X}{:02X}".format(int(mean[0]), int(mean[1]), int(mean[2]))


# ---------------------------------------------------------------------------
# Detectors
# ---------------------------------------------------------------------------


def _detect_rects(
    img_gray: np.ndarray, img_rgb: np.ndarray,
    config: dict, mapping: dict, slide_w: float, slide_h: float,
) -> list[dict[str, Any]]:
    """Canny + findContours → rect border candidates."""
    prims: list[dict[str, Any]] = []
    edges = cv2.Canny(img_gray, 30, 100)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    h, w = img_gray.shape[:2]
    total_area = h * w

    for cnt in contours:
        area_px = cv2.contourArea(cnt)
        if area_px <= 0:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
        rx, ry, rw, rh = cv2.boundingRect(cnt)
        if rw < config["min_width_px"] or rh < config["min_height_px"]:
            continue

        # Rectangularity
        rect_area = rw * rh
        if rect_area <= 0:
            continue
        area_ratio = area_px / rect_area

        # Filter by area, aspect, and rectangularity
        ar = rw / max(rh, 1)
        if ar < 0.2 or ar > 5:
            continue
        if area_ratio > 0.85 or area_ratio < 0.4:
            continue
        if rect_area / total_area < config["min_rect_area_ratio"]:
            continue
        if rect_area / total_area > config["max_rect_area_ratio"]:
            continue

        bbox_slide = source_px_bbox_to_slide_bbox(
            [float(rx), float(ry), float(rx+rw), float(ry+rh)], mapping,
        )
        if bbox_slide is None:
            continue
        if bbox_slide["x"] < 0 or bbox_slide["y"] < 0 or bbox_slide["x"] + bbox_slide["w"] > slide_w + 0.01 or bbox_slide["y"] + bbox_slide["h"] > slide_h + 0.01:
            continue

        line_color = _estimate_rect_line_color(img_rgb, rx, ry, rx+rw, ry+rh)

        prims.append({
            "primitive_type": "rect", "role": "panel_border",
            "bbox": bbox_slide,
            "style": {"fill_color": None, "line_color": line_color,
                       "line_width": 1.0, "dash": False, "opacity": 1.0},
            "z_order": 1, "confidence": round(min(area_ratio, 0.8), 2),
            "source": "cv_canny_rect_detector",
            "metadata": {"bbox_source_px": [rx, ry, rx+rw, ry+rh],
                         "detector": "canny_contour"},
        })

    return prims


def _detect_filled_rects(
    img_rgb: np.ndarray, config: dict, mapping: dict,
    slide_w: float, slide_h: float,
) -> list[dict[str, Any]]:
    """Detect low-texture, uniform-color regions as filled rects."""
    prims: list[dict[str, Any]] = []
    h, w = img_rgb.shape[:2]
    # Downscale for speed
    scale = 0.5
    small = cv2.resize(img_rgb, (int(w*scale), int(h*scale)))
    gray_small = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)

    edges = cv2.Canny(gray_small, 10, 40)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    total_area = h * w

    for cnt in contours:
        rx_s, ry_s, rw_s, rh_s = cv2.boundingRect(cnt)
        rx, ry = int(rx_s/scale), int(ry_s/scale)
        rw_, rh_ = int(rw_s/scale), int(rh_s/scale)

        if rw_ < 30 or rh_ < 15:
            continue
        area_ratio = (rw_ * rh_) / total_area
        if area_ratio < 0.003 or area_ratio > 0.6:
            continue

        fill = _estimate_fill_color(img_rgb, rx, ry, rx+rw_, ry+rh_)
        if fill is None:
            continue

        bbox_slide = source_px_bbox_to_slide_bbox(
            [float(rx), float(ry), float(rx+rw_), float(ry+rh_)], mapping,
        )
        if bbox_slide is None:
            continue

        prims.append({
            "primitive_type": "rect", "role": "background_block",
            "bbox": bbox_slide,
            "style": {"fill_color": fill, "line_color": None,
                       "line_width": 0, "dash": False, "opacity": 1.0},
            "z_order": 0, "confidence": 0.55,
            "source": "cv_filled_rect_detector",
            "metadata": {"bbox_source_px": [rx, ry, rx+rw_, ry+rh_],
                         "detector": "filled_rect"},
        })

    return prims


def _detect_lines(
    img_gray: np.ndarray, img_rgb: np.ndarray,
    config: dict, mapping: dict, slide_w: float, slide_h: float,
) -> list[dict[str, Any]]:
    """HoughLinesP-based line detection."""
    prims: list[dict[str, Any]] = []

    edges = cv2.Canny(img_gray, 50, 150)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi/180, threshold=40,
        minLineLength=config["min_line_length_px"],
        maxLineGap=10,
    )
    if lines is None:
        return prims

    angle_tol = config["angle_tolerance_deg"]
    h, w = img_gray.shape[:2]

    for line in lines:
        x1, y1, x2, y2 = map(int, line[0])
        dx, dy = x2 - x1, y2 - y1
        length = np.sqrt(dx*dx + dy*dy)
        if length < config["min_line_length_px"]:
            continue

        angle = abs(np.degrees(np.arctan2(dy, dx)))
        is_horiz = angle < angle_tol or angle > 180 - angle_tol
        is_vert = abs(angle - 90) < angle_tol

        if not is_horiz and not is_vert:
            continue

        start_slide = source_px_point_to_slide_point(float(x1), float(y1), mapping)
        end_slide = source_px_point_to_slide_point(float(x2), float(y2), mapping)
        if start_slide is None or end_slide is None:
            continue
        if (start_slide["x"] < 0 or start_slide["y"] < 0
                or end_slide["x"] > slide_w + 0.01 or end_slide["y"] > slide_h + 0.01):
            continue

        # Sample line color
        pts = np.linspace(0, 1, min(5, int(length)))[:, None]
        samples_x = (x1 + pts.flatten() * dx).astype(int)
        samples_y = (y1 + pts.flatten() * dy).astype(int)
        valid = (samples_x >= 0) & (samples_x < w) & (samples_y >= 0) & (samples_y < h)
        if valid.sum() > 0:
            px = img_rgb[samples_y[valid], samples_x[valid]]
            med = np.median(px, axis=0)
            line_color = "#{:02X}{:02X}{:02X}".format(int(med[0]), int(med[1]), int(med[2]))
        else:
            line_color = "#666666"

        prims.append({
            "primitive_type": "line",
            "role": "vertical_rule" if is_vert else "divider",
            "start": start_slide, "end": end_slide,
            "style": {"line_color": line_color, "line_width": 1.0,
                       "dash": False, "opacity": 1.0},
            "z_order": 5, "confidence": 0.55,
            "source": "cv_hough_line_detector",
            "metadata": {
                "start_source_px": [x1, y1], "end_source_px": [x2, y2],
                "detector": "hough_lines",
                "is_horizontal": is_horiz, "is_vertical": is_vert,
            },
        })

    return prims


def _detect_ellipses(
    img_rgb: np.ndarray, img_hsv: np.ndarray,
    config: dict, mapping: dict, slide_w: float, slide_h: float,
) -> list[dict[str, Any]]:
    """Detect yellow/orange circular markers (for numbered lists)."""
    prims: list[dict[str, Any]] = []

    # Yellow range in HSV
    lower = np.array([15, 80, 80])
    upper = np.array([35, 255, 255])
    mask = cv2.inRange(img_hsv, lower, upper)

    # Also try a wider orange/gold range
    lower2 = np.array([10, 60, 60])
    upper2 = np.array([45, 255, 255])
    mask2 = cv2.inRange(img_hsv, lower2, upper2)
    mask = cv2.bitwise_or(mask, mask2)

    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    for cnt in contours:
        area_px = cv2.contourArea(cnt)
        if area_px < config["min_marker_area_px"] or area_px > config["max_marker_area_px"]:
            continue
        peri = cv2.arcLength(cnt, True)
        if peri <= 0:
            continue
        circularity = 4 * np.pi * area_px / (peri * peri)

        rx, ry, rw, rh = cv2.boundingRect(cnt)
        ar = rw / max(rh, 1)
        if ar < 0.5 or ar > 2.0:
            continue
        if circularity < config["ellipse_circularity"]:
            continue

        bbox_slide = source_px_bbox_to_slide_bbox(
            [float(rx), float(ry), float(rx+rw), float(ry+rh)], mapping,
        )
        if bbox_slide is None:
            continue
        if bbox_slide["x"] < 0 or bbox_slide["y"] < 0 or bbox_slide["x"] + bbox_slide["w"] > slide_w + 0.01 or bbox_slide["y"] + bbox_slide["h"] > slide_h + 0.01:
            continue

        # Estimate fill color
        cropped = img_rgb[ry:ry+rh, rx:rx+rw]
        if cropped.size > 0:
            med = np.median(cropped.reshape(-1, 3), axis=0)
            fill = "#{:02X}{:02X}{:02X}".format(int(med[0]), int(med[1]), int(med[2]))
        else:
            fill = "#F2C94C"

        prims.append({
            "primitive_type": "ellipse", "role": "number_marker",
            "bbox": bbox_slide,
            "style": {"fill_color": fill, "line_color": fill,
                       "line_width": 1.0, "dash": False, "opacity": 1.0},
            "z_order": 10, "confidence": round(min(circularity, 0.85), 2),
            "source": "cv_ellipse_marker_detector",
            "metadata": {
                "bbox_source_px": [rx, ry, rx+rw, ry+rh],
                "detector": "yellow_circle_marker",
                "circularity": round(circularity, 3),
            },
        })

    return prims


# ---------------------------------------------------------------------------
# Content-aware filtering
# ---------------------------------------------------------------------------


def _compute_iou(a: dict[str, float], b: dict[str, float]) -> float:
    """Short name alias for _bbox_iou with same signature."""
    return _bbox_iou(a, b)


def _filter_by_text_overlap(
    prims: list[dict[str, Any]], text_bboxes: list[dict[str, float]],
    max_iou: float = 0.5,
) -> list[dict[str, Any]]:
    """Drop primitives that overlap heavily with text regions."""
    kept: list[dict[str, Any]] = []
    for p in prims:
        if "bbox" not in p:
            # lines use start/end — check if they pass through text regions
            if not _line_intersects_bboxes(p, text_bboxes):
                kept.append(p)
            continue
        overlap = False
        for tb in text_bboxes:
            if _compute_iou(p["bbox"], tb) > max_iou:
                overlap = True
                break
        if not overlap:
            kept.append(p)
    return kept


def _line_intersects_bboxes(line: dict, text_bboxes: list[dict]) -> bool:
    """Check if a line primitive intersects any text bbox."""
    start = line.get("start", {})
    end_ = line.get("end", {})
    sx, sy = start.get("x", 0), start.get("y", 0)
    ex, ey = end_.get("x", 0), end_.get("y", 0)
    for tb in text_bboxes:
        # Simple AABB-segment check
        tx, ty, tw, th = tb.get("x", 0), tb.get("y", 0), tb.get("w", 0), tb.get("h", 0)
        # Check if line segment intersects AABB or is very close
        pts = [(sx, sy), (ex, ey)]
        for px, py in pts:
            if tx - 0.02 <= px <= tx + tw + 0.02 and ty - 0.02 <= py <= ty + th + 0.02:
                return True
    return False


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def detect_visual_primitives(
    image_path: str | Path,
    slide_ir: dict[str, Any],
    raw_regions: dict[str, Any] | None = None,
    crop_info: dict[str, Any] | None = None,
    *,
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Detect visual primitives from *image_path*.

    Returns: ``(visual_primitives_ir, report)``
    """
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    img_path = Path(image_path)
    if not img_path.exists():
        return _empty_result(img_path.name), {
            "ok": False, "error": "image not found",
            "visual_primitive_count": 0, "warnings": [{"type": "image_not_found"}],
        }

    # Load image
    img_bgr = cv2.imread(str(img_path))
    if img_bgr is None:
        return _empty_result(img_path.name), {
            "ok": False, "error": "cv2.imread failed",
            "visual_primitive_count": 0, "warnings": [{"type": "image_read_failed"}],
        }

    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    img_gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    img_hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    h, w = img_rgb.shape[:2]

    # Build coordinate mapping
    slide = slide_ir.get("slide", {})
    slide_w = float(slide.get("width", 13.333333))
    slide_h_ = float(slide.get("height", 7.5))

    # Try to get page_size from raw_regions
    page_w, page_h = 368.0, 276.0
    if raw_regions:
        regions_list = raw_regions if isinstance(raw_regions, list) else raw_regions.get("elements", [])
        if isinstance(raw_regions, dict) and regions_list is raw_regions:
            regions_list = []
        if isinstance(raw_regions, list):
            regions_list = raw_regions
        if regions_list:
            meta = regions_list[0].get("metadata", {})
            ps = meta.get("page_size")
            if ps and len(ps) == 2:
                page_w, page_h = float(ps[0]), float(ps[1])

    # Content bbox from crop_info
    content_bbox_mineru: list[float] | None = None
    if crop_info:
        cb = crop_info.get("content_bbox_mineru")
        if cb and len(cb) == 4:
            content_bbox_mineru = [float(v) for v in cb]

    # If no crop_info, use full page
    if content_bbox_mineru is None:
        content_bbox_mineru = [0.0, 0.0, page_w, page_h]

    mapping = _build_px_to_slide_mapping(
        float(w), float(h), page_w, page_h,
        content_bbox_mineru, slide_w, slide_h_,
    )
    if mapping is None:
        return _empty_result(img_path.stem), {
            "ok": False, "error": "coordinate mapping failed",
            "visual_primitive_count": 0, "warnings": [{"type": "mapping_failed"}],
        }

    # Collect text bboxes from slide_ir for filtering
    text_bboxes: list[dict[str, float]] = [
        el["bbox"] for el in slide_ir.get("elements", [])
        if el.get("kind") == "text" and "bbox" in el
    ]

    # Run detectors
    all_prims: list[dict[str, Any]] = []

    if cfg["detect_rects"]:
        rects = _detect_rects(img_gray, img_rgb, cfg, mapping, slide_w, slide_h_)
        rects.sort(key=lambda p: p["confidence"], reverse=True)
        all_prims += rects[: cfg.get("max_rects_to_keep", 30)]
    if cfg["detect_filled_rects"]:
        filled = _detect_filled_rects(img_rgb, cfg, mapping, slide_w, slide_h_)
        filled.sort(key=lambda p: p["confidence"], reverse=True)
        all_prims += filled[: cfg.get("max_rects_to_keep", 10)]
    if cfg["detect_lines"]:
        lines = _detect_lines(img_gray, img_rgb, cfg, mapping, slide_w, slide_h_)
        lines.sort(key=lambda p: p["confidence"], reverse=True)
        all_prims += lines[: cfg.get("max_lines_to_keep", 30)]
    if cfg["detect_ellipses"]:
        ells = _detect_ellipses(img_rgb, img_hsv, cfg, mapping, slide_w, slide_h_)
        ells.sort(key=lambda p: p["confidence"], reverse=True)
        all_prims += ells[: cfg.get("max_ellipses_to_keep", 10)]

    # Filter by confidence
    low_conf_dropped = [p for p in all_prims if p["confidence"] < cfg["min_confidence"]]
    all_prims = [p for p in all_prims if p["confidence"] >= cfg["min_confidence"]]

    # Deduplicate
    before_dedup = len(all_prims)
    all_prims = _deduplicate_primitives(all_prims, cfg["iou_threshold"])
    dup_dropped = before_dedup - len(all_prims)

    # Filter by text overlap (except for background blocks)
    before_overlap = len(all_prims)
    to_check = [p for p in all_prims if p.get("role") != "background_block"]
    filtered = _filter_by_text_overlap(to_check, text_bboxes)
    bgs = [p for p in all_prims if p.get("role") == "background_block"]
    all_prims = filtered + bgs
    overlap_dropped = before_overlap - len(all_prims)

    # Assign IDs
    for i, p in enumerate(all_prims):
        p["id"] = f"vp_{i+1:04d}"

    # Build histograms
    type_hist: dict[str, int] = {}
    role_hist: dict[str, int] = {}
    for p in all_prims:
        pt = p["primitive_type"]; type_hist[pt] = type_hist.get(pt, 0) + 1
        pr = p.get("role", "?"); role_hist[pr] = role_hist.get(pr, 0) + 1

    # Build VisualPrimitiveIR
    vp_ir: dict[str, Any] = {
        "schema_version": "visual_primitive_ir_v1",
        "run_id": img_path.stem,
        "coord_space": "slide",
        "slide_size": {"width": slide_w, "height": slide_h_, "unit": "inch"},
        "primitives": all_prims,
    }

    total_raw = (low_conf_dropped + all_prims + [{}]*dup_dropped + [{}]*overlap_dropped)
    report: dict[str, Any] = {
        "ok": True,
        "run_id": img_path.stem,
        "input_image": str(img_path),
        "visual_primitive_count": len(all_prims) + len(low_conf_dropped) + dup_dropped + overlap_dropped,
        "kept_primitive_count": len(all_prims),
        "dropped_primitive_count": (len(low_conf_dropped) + dup_dropped + overlap_dropped),
        "rect_count": type_hist.get("rect", 0),
        "filled_rect_count": len([p for p in all_prims if p.get("role") == "background_block"]),
        "line_count": type_hist.get("line", 0),
        "ellipse_count": type_hist.get("ellipse", 0),
        "low_confidence_drop_count": len(low_conf_dropped),
        "duplicate_drop_count": dup_dropped,
        "overlap_drop_count": overlap_dropped,
        "bbox_out_of_bounds_count": 0,
        "shape_type_histogram": type_hist,
        "role_histogram": role_hist,
        "mapping": {k: v for k, v in mapping.items() if not isinstance(v, list) or len(str(v)) < 200},
        "warnings": [],
    }

    if not all_prims:
        report["warnings"].append({"type": "no_primitives_detected"})

    return vp_ir, report


def _empty_result(run_id: str = "unknown") -> dict[str, Any]:
    return {
        "schema_version": VISUAL_PRIMITIVE_SCHEMA,
        "run_id": run_id,
        "coord_space": "slide",
        "slide_size": {"width": 13.333333, "height": 7.5, "unit": "inch"},
        "primitives": [],
    }
