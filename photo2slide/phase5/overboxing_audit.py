"""Phase 5A v8.6: Overboxing audit — detect excessive panel borders.

Flags slides where too many / too small / single-text panel borders
indicate over-fitting.
"""

from __future__ import annotations

from typing import Any

MAX_PANEL_BORDER_PER_SLIDE = 6
MAX_SINGLE_TEXT_PANELS = 2
MAX_TINY_BORDERS = 3
MAX_PANEL_DENSITY = 0.15  # fraction of slide area covered by panels


def audit_overboxing(
    panels: list[dict[str, Any]],
    shapes: list[dict[str, Any]] | None = None,
    slide_w: float = 13.333333, slide_h: float = 7.5,
    max_borders: int = MAX_PANEL_BORDER_PER_SLIDE,
) -> dict[str, Any]:
    """Detect overboxing risk from panel candidates and rendered shapes.

    Returns a dict with overboxing flags and reasons.
    """
    reasons: list[str] = []

    panel_border_count = len(panels)

    single_text_count = sum(
        1 for p in panels
        if p.get("role") == "text_panel" and p.get("text_count", 0) == 1
    )

    tiny_count = sum(
        1 for p in panels
        if (float(p.get("bbox", {}).get("h", 0)) < 0.45 or
            float(p.get("bbox", {}).get("w", 0)) < 1.0)
    )

    # Nested panels
    nested_count = 0
    for i, pi in enumerate(panels):
        bi = pi.get("bbox", {})
        for j, pj in enumerate(panels):
            if i >= j:
                continue
            bj = pj.get("bbox", {})
            if _fully_contains(bi, bj) or _fully_contains(bj, bi):
                nested_count += 1

    # Panel density
    total_panel_area = sum(
        float(p.get("bbox", {}).get("w", 0)) * float(p.get("bbox", {}).get("h", 0))
        for p in panels
    )
    slide_area = slide_w * slide_h
    panel_density = round(total_panel_area / slide_area, 4) if slide_area > 0 else 0.0

    # --- Risk assessment ---
    if panel_border_count > max_borders:
        reasons.append("panel_border_count_exceeds_limit")
    if single_text_count > MAX_SINGLE_TEXT_PANELS:
        reasons.append("too_many_single_text_panels")
    if tiny_count > MAX_TINY_BORDERS:
        reasons.append("too_many_tiny_borders")
    if nested_count > 0:
        reasons.append("nested_panels_detected")
    if panel_density > MAX_PANEL_DENSITY:
        reasons.append("high_panel_density")

    overboxing_risk = len(reasons) > 0

    return {
        "panel_border_count": panel_border_count,
        "single_text_panel_count": single_text_count,
        "tiny_panel_border_count": tiny_count,
        "nested_panel_border_count": nested_count,
        "panel_density": panel_density,
        "max_panel_border_per_slide": max_borders,
        "overboxing_risk": overboxing_risk,
        "overboxing_reasons": reasons if reasons else None,
    }


def _fully_contains(a: dict, b: dict) -> bool:
    ax = float(a.get("x", 0)); ay = float(a.get("y", 0))
    ax2 = ax + float(a.get("w", 0)); ay2 = ay + float(a.get("h", 0))
    bx = float(b.get("x", 0)); by = float(b.get("y", 0))
    bx2 = bx + float(b.get("w", 0)); by2 = by + float(b.get("h", 0))
    return (bx >= ax and by >= ay and bx2 <= ax2 and by2 <= ay2)
