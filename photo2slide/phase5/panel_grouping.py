"""Phase 5A v8.5: Deterministic element clustering → PanelIR candidates.

Groups SlideIR text/image/table elements into spatial clusters using
overlap + proximity heuristics.  Each cluster becomes a panel candidate.
"""

from __future__ import annotations

from typing import Any

from photo2slide.phase5.panel_ir import compute_panel_bbox

# Minimum element area (inch²) to participate in clustering
MIN_ELEMENT_AREA = 0.0005   # roughly 0.07% of slide

# Distance / overlap thresholds
XY_DISTANCE_THRESH = 0.35   # inch
OVERLAP_RATIO_MIN   = 0.25


def _element_bbox(el: dict[str, Any]) -> dict[str, float] | None:
    b = el.get("bbox")
    if not b:
        return None
    w = float(b.get("w", 0))
    h = float(b.get("h", 0))
    if w <= 0 or h <= 0:
        return None
    slide_w, slide_h = 13.333333, 7.5
    if w * h < MIN_ELEMENT_AREA * slide_w * slide_h:
        return None
    return {"x": float(b["x"]), "y": float(b["y"]), "w": w, "h": h}


def _x_overlap(a: dict[str, float], b: dict[str, float]) -> float:
    ax1, ax2 = a["x"], a["x"] + a["w"]
    bx1, bx2 = b["x"], b["x"] + b["w"]
    inter = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    return inter / min(a["w"], b["w"]) if min(a["w"], b["w"]) > 0 else 0.0


def _y_overlap(a: dict[str, float], b: dict[str, float]) -> float:
    ay1, ay2 = a["y"], a["y"] + a["h"]
    by1, by2 = b["y"], b["y"] + b["h"]
    inter = max(0.0, min(ay2, by2) - max(ay1, by1))
    return inter / min(a["h"], b["h"]) if min(a["h"], b["h"]) > 0 else 0.0


def _y_distance(a: dict[str, float], b: dict[str, float]) -> float:
    """Vertical gap between two bboxes (≥0 if separated, <0 if overlapping)."""
    top = max(a["y"] + a["h"], b["y"] + b["h"])
    bot = min(a["y"], b["y"])
    return max(0.0, max(a["y"], b["y"]) - min(a["y"] + a["h"], b["y"] + b["h"]))


def _should_merge(a: dict[str, float], b: dict[str, float]) -> bool:
    """Return True if two element bboxes should belong to the same panel."""
    xov = _x_overlap(a, b)
    yov = _y_overlap(a, b)
    yd = _y_distance(a, b)

    # Strong horizontal overlap → merge if vertically close
    if xov > OVERLAP_RATIO_MIN and yd < XY_DISTANCE_THRESH:
        return True
    # Strong vertical overlap → merge if horizontally close
    if yov > OVERLAP_RATIO_MIN and abs(
        (a["x"] + a["w"] / 2) - (b["x"] + b["w"] / 2)
    ) < XY_DISTANCE_THRESH:
        return True

    return False


def group_elements_into_panels(
    slide_ir: dict[str, Any],
    pad_lr: float = 0.12,
    pad_tb: float = 0.10,
) -> list[dict[str, Any]]:
    """Group SlideIR elements into deterministic panel clusters.

    Returns a list of panel candidate dicts suitable for building PanelIR.
    """
    slide_w = float(slide_ir.get("slide", {}).get("width", 13.333333))
    slide_h = float(slide_ir.get("slide", {}).get("height", 7.5))

    # 1. Collect eligible elements
    entries: list[tuple[str, dict[str, Any], dict[str, float]]] = []
    for el in slide_ir.get("elements", []):
        kind = el.get("kind", "")
        if kind not in ("text", "image"):
            continue
        if kind == "text" and not (el.get("text", "") or "").strip():
            continue  # skip empty text
        bbox = _element_bbox(el)
        if bbox is None:
            continue
        entries.append((el["id"], el, bbox))

    if not entries:
        return []

    # 2. Union-find clustering
    parent = list(range(len(entries)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            if _should_merge(entries[i][2], entries[j][2]):
                union(i, j)

    # 3. Build cluster map
    clusters: dict[int, list[int]] = {}
    for i in range(len(entries)):
        root = find(i)
        clusters.setdefault(root, []).append(i)

    # 4. Build panel candidates
    panels: list[dict[str, Any]] = []
    for root, indices in clusters.items():
        eids = [entries[i][0] for i in indices]
        bboxes = [entries[i][2] for i in indices]
        panel_bbox = compute_panel_bbox(bboxes, pad_lr, pad_tb, slide_w, slide_h)

        # Determine role hint: text-only vs mixed
        has_text = any(entries[i][1].get("kind") == "text" for i in indices)
        has_image = any(entries[i][1].get("kind") == "image" for i in indices)
        if has_text and has_image:
            hint = "mixed_content_panel"
        elif has_image:
            hint = "image_panel"
        else:
            hint = "text_panel"

        panels.append({
            "id": f"panel_{(len(panels)+1):04d}",
            "role": hint,
            "element_ids": eids,
            "bbox": panel_bbox,
            "padding": {"left": pad_lr, "right": pad_lr, "top": pad_tb, "bottom": pad_tb},
            "source": "deterministic_cluster",
            "confidence": 1.0,
            "text_count": sum(1 for i in indices if entries[i][1].get("kind") == "text"),
            "image_count": sum(1 for i in indices if entries[i][1].get("kind") == "image"),
        })

    return panels
