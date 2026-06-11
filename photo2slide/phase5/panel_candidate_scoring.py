"""Phase 5A v8.6: Panel candidate scoring and top-K selection.

Scores each panel candidate based on composition, area, and VLM overlap.
Filters low-score candidates and limits per-slide panel count.
"""

from __future__ import annotations

from typing import Any

# v8.6 thresholds
DEFAULT_SCORE_THRESHOLD = 0.45
DEFAULT_MAX_PANELS = 6


def score_panel_candidate(
    panel: dict[str, Any],
    vlm_primitives: list[dict[str, Any]] | None = None,
    slide_w: float = 13.333333, slide_h: float = 7.5,
) -> tuple[dict[str, Any], float]:
    """Score a panel candidate and return (enriched_panel, score)."""
    score = 0.0
    reasons: list[str] = []
    rejects: list[str] = []
    panel = dict(panel)

    text_count = int(panel.get("text_count", 0))
    image_count = int(panel.get("image_count", 0))
    total_count = text_count + image_count
    bbox = panel.get("bbox", {})
    area = float(bbox.get("w", 0)) * float(bbox.get("h", 0))
    slide_area = slide_w * slide_h

    # --- Scoring ---

    # +0.35 mixed text + image/table
    if text_count > 0 and image_count > 0:
        score += 0.35
        reasons.append("mixed_text_image")

    # +0.25 multiple text elements
    if text_count > 1:
        score += 0.25
        reasons.append("multi_text")

    # +0.20 area in reasonable range (2% - 40% of slide)
    area_ratio = area / slide_area if slide_area > 0 else 0
    if 0.025 <= area_ratio <= 0.40:
        score += 0.20
        reasons.append("reasonable_area")

    # +0.15 overlaps VLM proposed panel_border/background
    if vlm_primitives:
        for vp in vlm_primitives:
            if vp.get("role") in ("panel_border", "panel_background"):
                vb = vp.get("bbox", {})
                if vb and _bbox_iou(bbox, vb) > 0.05:
                    score += 0.15
                    reasons.append("vlm_overlap")
                    break

    # +0.10 balanced aspect ratio (0.5–3.0)
    bw, bh = float(bbox.get("w", 0)), float(bbox.get("h", 0))
    ar = bw / bh if bh > 0 else 0
    if 0.5 <= ar <= 3.0:
        score += 0.10
        reasons.append("balanced_aspect")

    # --- Penalties ---

    # -0.40 single text only
    if text_count == 1 and image_count == 0:
        score -= 0.40
        rejects.append("single_text_only")

    # -0.30 tiny area (< 2.5% of slide or height < 0.45")
    if area_ratio < 0.025 or bh < 0.45:
        score -= 0.30
        rejects.append("tiny_area" if area_ratio < 0.025 else "tiny_height")

    # -0.25 likely bullet/number marker (very small + single text)
    if area_ratio < 0.01 and text_count == 1:
        score -= 0.25
        rejects.append("likely_marker")

    # -0.20 title bar region (near top of slide)
    py = float(bbox.get("y", 0))
    if py < 0.8 and bh < 0.5:
        score -= 0.20
        rejects.append("title_bar_region")

    # -0.20 narrow width (< 1.0 inch)
    if bw < 1.0:
        score -= 0.20
        rejects.append("too_narrow")

    score = round(max(0.0, score), 4)

    panel["candidate_score"] = score
    panel["candidate_reasons"] = reasons
    panel["candidate_reject_reasons"] = rejects

    return panel, score


def filter_and_rank_panels(
    panels: list[dict[str, Any]],
    vlm_primitives: list[dict[str, Any]] | None = None,
    score_threshold: float = DEFAULT_SCORE_THRESHOLD,
    max_panels: int = DEFAULT_MAX_PANELS,
    slide_w: float = 13.333333, slide_h: float = 7.5,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Score, filter, and top-K select panel candidates.

    Returns ``(filtered_panels, report)``.
    """
    scored: list[tuple[dict[str, Any], float]] = []
    for p in panels:
        enriched, s = score_panel_candidate(p, vlm_primitives, slide_w, slide_h)
        scored.append((enriched, s))

    # Filter below threshold
    above_threshold = [(p, s) for p, s in scored if s >= score_threshold]
    dropped_below = len(scored) - len(above_threshold)

    # Sort by score desc
    above_threshold.sort(key=lambda x: x[1], reverse=True)

    # Top-K
    top_k = above_threshold[:max_panels]
    truncated = max(0, len(above_threshold) - max_panels)

    filtered = [p for p, _ in top_k]

    report = {
        "panel_candidate_count_raw": len(panels),
        "panel_candidate_count_after_filter": len(filtered),
        "panel_candidate_dropped_below_threshold": dropped_below,
        "panel_candidate_truncated_by_topk": truncated,
        "max_panel_border_per_slide": max_panels,
        "panel_candidate_score_threshold": score_threshold,
        "panel_candidate_topk_applied": truncated > 0,
        "panel_candidate_histogram": {
            "mixed_content": sum(1 for p in filtered if p.get("role") == "mixed_content_panel"),
            "image": sum(1 for p in filtered if p.get("role") == "image_panel"),
            "text": sum(1 for p in filtered if p.get("role") == "text_panel"),
        },
    }
    return filtered, report


def _bbox_iou(a: dict, b: dict) -> float:
    ax = float(a.get("x", 0)); ay = float(a.get("y", 0))
    aw = float(a.get("w", 0)); ah = float(a.get("h", 0))
    bx = float(b.get("x", 0)); by = float(b.get("y", 0))
    bw = float(b.get("w", 0)); bh = float(b.get("h", 0))
    ix = max(ax, bx); iy = max(ay, by)
    ix2 = min(ax + aw, bx + bw); iy2 = min(ay + ah, by + bh)
    if ix2 <= ix or iy2 <= iy: return 0.0
    inter = (ix2 - ix) * (iy2 - iy)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0
