"""Step 1: Filter Phase 1 RawRegionIR → candidate regions for rendering."""

from __future__ import annotations

from typing import Any


def filter_regions(
    regions: list[dict[str, Any]],
    *,
    drop_header_footer: bool = True,
    min_area_ratio: float = 0.00001,
    page_size: list[float] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Return ``(kept, dropped, filter_report)``.

    Each kept/dropped entry is a **full** region dict augmented with
    ``phase2.filter_action`` and ``phase2.filter_reason``.

    Rules (in order):
    1. ``render_candidate=False`` → drop
    2. header/footer → drop
    3. unknown → drop
    4. empty text and no asset → drop
    5. bbox invalid → drop
    6. too small (area_ratio < *min_area_ratio*) → drop
    """
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []

    # Resolve page_size for area-ratio filtering
    pw: float | None = None
    ph: float | None = None
    if page_size and len(page_size) == 2:
        pw, ph = float(page_size[0]), float(page_size[1])
    elif regions:
        ps = regions[0].get("metadata", {}).get("page_size")
        if ps and len(ps) == 2:
            pw, ph = float(ps[0]), float(ps[1])

    page_area = (pw * ph) if (pw is not None and ph is not None) else None

    for r in regions:
        meta = r.get("metadata", {})
        rt = r.get("region_type", "unknown")
        st = r.get("source_type", "unknown")

        reason: str | None = None

        # Rule 1: render_candidate
        if not meta.get("render_candidate"):
            reason = "render_candidate_false"

        # Rule 2: header/footer
        elif drop_header_footer and rt in ("header", "footer"):
            reason = "header_footer_dropped"

        # Rule 3: unknown
        elif rt == "unknown":
            reason = "unknown_region_type"

        # Rule 4: empty text + no asset
        elif not r.get("text") and not r.get("asset"):
            reason = "empty_no_asset"

        # Rule 5: invalid bbox
        bbox = r.get("bbox_px")
        if reason is None and (not bbox or len(bbox) != 4 or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]):
            reason = "invalid_bbox"

        # Rule 6: too small (P1-1)
        if reason is None and page_area is not None and bbox and len(bbox) == 4:
            bw = bbox[2] - bbox[0]
            bh = bbox[3] - bbox[1]
            area_ratio = (bw * bh) / page_area if page_area > 0 else 1.0
            if area_ratio < min_area_ratio:
                # But don't drop image/caption/assets aggressively
                if rt not in ("image", "caption") or area_ratio == 0.0:
                    reason = "too_small"

        # Apply action — always store FULL region dict
        r_copy = dict(r)
        if reason:
            r_copy["phase2"] = {"filter_action": "drop", "filter_reason": reason}
            dropped.append(r_copy)
        else:
            r_copy["phase2"] = {"filter_action": "keep", "filter_reason": "render_candidate_true"}
            kept.append(r_copy)

    # Build report (summary only)
    drop_reason_counts: dict[str, int] = {}
    for d in dropped:
        key = d["phase2"]["filter_reason"]
        drop_reason_counts[key] = drop_reason_counts.get(key, 0) + 1

    report: dict[str, Any] = {
        "input_region_count": len(regions),
        "kept_region_count": len(kept),
        "dropped_region_count": len(dropped),
        "drop_reason_counts": drop_reason_counts,
        "kept_ids": [r["id"] for r in kept],
        "dropped": [
            {
                "id": d["id"],
                "reason": d["phase2"]["filter_reason"],
                "source_type": d.get("source_type"),
                "region_type": d.get("region_type"),
            }
            for d in dropped
        ],
    }

    return kept, dropped, report
