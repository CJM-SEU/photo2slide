"""Phase 0 Preprocess: validate VLM-proposed slide boundary corners.

Checks:
1. schema_version is correct
2. image_size matches actual image (within tolerance)
3. All four corners present
4. All coordinates within image bounds
5. Quadrilateral is convex
6. Point ordering: TL / TR / BR / BL
7. Area is not too small
8. Does not look like internal image / table / chart region
9. confidence >= 0.5
10. Homography is constructible
"""

from __future__ import annotations

import logging
import math
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "slide_boundary_proposal_v1"
MIN_CONFIDENCE = 0.5
MIN_AREA_RATIO = 0.15       # at least 15% of image area (tightened from 0.05)
MAX_AREA_RATIO = 0.99       # can't be larger than image
CORNER_KEYS = ("top_left", "top_right", "bottom_right", "bottom_left")
IMAGE_SIZE_TOLERANCE = 4    # px tolerance between declared and actual size


def validate_slide_boundary(
    parsed: dict[str, Any] | None,
    actual_image_size: tuple[int, int],
    *,
    min_confidence: float = MIN_CONFIDENCE,
) -> dict[str, Any]:
    """Validate a VLM-proposed slide boundary.

    Returns::

        {
            "ok": True,
            "boundary_ok": True,
            "errors": [],
            "warnings": [],
            "corners_px": {...},
            "confidence": 0.88,
            "area_ratio": 0.65,
            "boundary_type": "convex_quad",
        }
    """
    errors: list[str] = []
    warnings: list[str] = []

    if parsed is None:
        return {
            "ok": False, "boundary_ok": False,
            "errors": ["parsed_json_is_null"], "warnings": [],
            "corners_px": None, "confidence": None,
            "area_ratio": None, "boundary_type": None,
        }

    img_w, img_h = actual_image_size
    result: dict[str, Any] = {
        "ok": False, "boundary_ok": False,
        "errors": errors, "warnings": warnings,
        "corners_px": None, "confidence": None,
        "area_ratio": None, "boundary_type": None,
    }

    # 1. schema_version
    sv = parsed.get("schema_version", "")
    if sv != SCHEMA_VERSION:
        warnings.append(f"wrong_schema_version: got {sv!r} expected {SCHEMA_VERSION!r}")
        # non-fatal, continue validation

    # 2. image_size
    declared = parsed.get("image_size", {})
    dw = declared.get("width", 0)
    dh = declared.get("height", 0)
    if abs(dw - img_w) > IMAGE_SIZE_TOLERANCE or abs(dh - img_h) > IMAGE_SIZE_TOLERANCE:
        # The compressed image might differ from original — warn but tolerate
        warnings.append(f"image_size_mismatch: declared {dw}x{dh} actual {img_w}x{img_h}")
        # Use the declared size as coordinate space
        # If the declared size is very wrong, it's fatal
        if dw <= 0 or dh <= 0:
            errors.append("invalid_image_size")
            return result

    # Always use actual image size for bounds checking — VLM may misdeclare size.
    coord_w, coord_h = img_w, img_h

    # 3. All four corners present
    corners_px = parsed.get("corners_px", {})
    if not isinstance(corners_px, dict):
        errors.append("corners_px_not_dict")
        return result

    for k in CORNER_KEYS:
        if k not in corners_px:
            errors.append(f"missing_corner:{k}")
        else:
            pt = corners_px[k]
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                errors.append(f"invalid_corner_format:{k}")

    if errors:
        return result

    tl = tuple(corners_px["top_left"])
    tr = tuple(corners_px["top_right"])
    br = tuple(corners_px["bottom_right"])
    bl = tuple(corners_px["bottom_left"])
    pts = [tl, tr, br, bl]

    # 4. Coordinates within actual image bounds (tolerance ±10px)
    for i, (key, pt) in enumerate(zip(CORNER_KEYS, pts)):
        x, y = pt
        if not (-10 <= x <= coord_w + 10 and -10 <= y <= coord_h + 10):
            errors.append(f"corner_out_of_bounds:{key} ({x},{y}) vs ({coord_w},{coord_h})")

    # 5. Check convexity
    if len(errors) == 0:
        try:
            pts_np = np.array(pts, dtype=np.float32)
            if not _is_convex_quad(pts_np):
                errors.append("non_convex_quad")
        except Exception:
            errors.append("convex_check_failed")

    # 6. Point ordering (y-monotonic check for TL/TR/BR/BL)
    # TL should be among the top points, BR among the bottom
    if len(errors) == 0:
        ys = [pt[1] for pt in pts]
        # Top two should be TL, TR (order within top two doesn't matter)
        if tl[1] > bl[1] + 10 or tl[1] > br[1] + 10:
            warnings.append("top_left_below_bottom_point")
        if tr[1] > bl[1] + 10 or tr[1] > br[1] + 10:
            warnings.append("top_right_below_bottom_point")
        if bl[1] < tl[1] - 10 or bl[1] < tr[1] - 10:
            warnings.append("bottom_left_above_top_point")
        if br[1] < tl[1] - 10 or br[1] < tr[1] - 10:
            warnings.append("bottom_right_above_top_point")

    # 7. Area must be reasonable
    area_ratio = None
    if len(errors) == 0:
        try:
            pts_np = np.array(pts, dtype=np.float32)
            area_px = float(cv2.contourArea(pts_np))
            image_area = float(coord_w * coord_h)
            area_ratio = area_px / image_area if image_area > 0 else 0.0
            if area_ratio < MIN_AREA_RATIO:
                errors.append(f"area_too_small: {area_ratio:.3f} < {MIN_AREA_RATIO}")
            if area_ratio > MAX_AREA_RATIO:
                warnings.append(f"area_suspiciously_large: {area_ratio:.3f}")
        except Exception:
            errors.append("area_check_failed")

    # 8. Internal region check — slide should occupy a large area
    # (already enforced by MIN_AREA_RATIO)

    # 9. confidence threshold
    confidence = parsed.get("confidence", 0.0)
    if confidence < min_confidence:
        errors.append(f"low_confidence: {confidence:.2f} < {min_confidence}")

    # 10. Homography constructible
    homography_ok = False
    if len(errors) == 0:
        try:
            src = np.array(pts, dtype=np.float32)
            dst_w, dst_h = 1280, 720
            dst = np.array([[0, 0], [dst_w, 0], [dst_w, dst_h], [0, dst_h]], dtype=np.float32)
            H = cv2.getPerspectiveTransform(src, dst)
            if H is not None and H.shape == (3, 3):
                homography_ok = True
        except Exception:
            errors.append("homography_failed")

    result["corners_px"] = {k: list(v) for k, v in zip(CORNER_KEYS, pts)}
    result["confidence"] = confidence
    result["area_ratio"] = round(area_ratio, 4) if area_ratio is not None else None
    result["homography_ok"] = homography_ok
    result["boundary_type"] = "convex_quad" if len(errors) == 0 else "invalid"
    result["boundary_ok"] = len(errors) == 0
    result["ok"] = len(errors) == 0
    result["errors"] = errors
    result["warnings"] = warnings

    # P2-1: additional geometric indicators
    try:
        pts_np = np.array(pts, dtype=np.float32)
        # Aspect ratio of the detected quad (before warp)
        w_top = float(np.linalg.norm(pts_np[1] - pts_np[0]))
        w_bot = float(np.linalg.norm(pts_np[2] - pts_np[3]))
        h_left = float(np.linalg.norm(pts_np[3] - pts_np[0]))
        h_right = float(np.linalg.norm(pts_np[2] - pts_np[1]))
        avg_w = (w_top + w_bot) / 2.0
        avg_h = (h_left + h_right) / 2.0
        result["aspect_ratio_before_warp"] = round(avg_w / avg_h, 4) if avg_h > 0 else None
        # Edge margins
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        result["edge_margin"] = {
            "left": int(min(xs)), "right": int(coord_w - max(xs)),
            "top": int(min(ys)), "bottom": int(coord_h - max(ys)),
        }
        result["boundary_touches_image_edge"] = any(
            m <= 2 for m in [result["edge_margin"][k] for k in ("left", "right", "top", "bottom")]
        )
    except Exception:
        result["aspect_ratio_before_warp"] = None
        result["edge_margin"] = None
        result["boundary_touches_image_edge"] = None

    return result


def _is_convex_quad(pts: np.ndarray) -> bool:
    """Check if a 4-point quadrilateral is convex using cross products.

    All cross products of adjacent edges must have the same sign, and
    no three consecutive points may be collinear (that would be degenerate).
    """
    n = len(pts)
    signs = []
    degenerate = 0
    for i in range(n):
        p0 = pts[i]
        p1 = pts[(i + 1) % n]
        p2 = pts[(i + 2) % n]
        v1 = p1 - p0
        v2 = p2 - p1
        # 2-D cross product: v1.x * v2.y - v1.y * v2.x
        cross = float(v1[0] * v2[1] - v1[1] * v2[0])
        if abs(cross) < 1e-6:
            degenerate += 1  # collinear consecutive edges
            continue
        signs.append(1 if cross > 0 else -1)
    if degenerate > 0:
        return False  # any collinear triple → degenerate quad
    if not signs:
        return False
    return len(set(signs)) == 1
