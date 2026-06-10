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

    Rules:
    1. ``render_candidate=False`` → drop  (but list-child fallback may promote)
    2. header/footer → drop
    3. unknown → drop
    4. empty text and no asset → drop
    5. bbox invalid → drop
    6. too small → drop
    7. list-parent replaced by children → if list parent has >= 2 valid
       list-child text regions, drop the parent and keep children instead
    """
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    list_parent_replaced_count = 0
    list_child_rendered_count = 0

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

    # Build lookup by id
    by_id: dict[str, dict[str, Any]] = {r["id"]: r for r in regions}

    # ---- Pass 1: standard rules --------------------------------------------
    phased: list[dict[str, Any]] = []
    for r in regions:
        meta = r.get("metadata", {})
        rt = r.get("region_type", "unknown")
        st = r.get("source_type", "unknown")
        role = meta.get("render_role", "?")
        bbox = r.get("bbox_px")
        reason: str | None = None

        if not meta.get("render_candidate"):
            reason = "render_candidate_false"
        elif drop_header_footer and rt in ("header", "footer"):
            reason = "header_footer_dropped"
        elif rt == "unknown":
            reason = "unknown_region_type"
        elif not r.get("text") and not r.get("asset"):
            reason = "empty_no_asset"
        elif not bbox or len(bbox) != 4 or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
            reason = "invalid_bbox"
        elif (reason is None and page_area is not None and bbox and len(bbox) == 4):
            bw = bbox[2] - bbox[0]
            bh = bbox[3] - bbox[1]
            area_ratio = (bw * bh) / page_area if page_area > 0 else 1.0
            if area_ratio < min_area_ratio:
                if rt not in ("image", "caption") or area_ratio == 0.0:
                    reason = "too_small"

        r_copy = dict(r)
        if reason:
            r_copy["phase2"] = {"filter_action": "drop", "filter_reason": reason}
        else:
            r_copy["phase2"] = {"filter_action": "keep", "filter_reason": "render_candidate_true"}
        phased.append(r_copy)

    # ---- Pass 2: list children fallback -----------------------------------
    # Find kept list parents + their dropped text_child regions
    phased_by_id = {r["id"]: r for r in phased}
    promoted_ids: set[str] = set()
    demoted_ids: set[str] = set()

    for r in phased:
        if (r.get("region_type") != "list"
                or r["phase2"]["filter_action"] != "keep"):
            continue

        # Find valid children: must be text_child role, have text, valid bbox
        child_ids = r.get("children", [])
        valid_children: list[dict[str, Any]] = []
        for cid in child_ids:
            child = phased_by_id.get(cid)
            if child is None:
                continue
            cmeta = child.get("metadata", {})
            if cmeta.get("render_role") != "text_child":
                continue
            if not child.get("text"):
                continue
            cb = child.get("bbox_px")
            if not cb or len(cb) != 4 or cb[0] >= cb[2] or cb[1] >= cb[3]:
                continue
            valid_children.append(child)

        if len(valid_children) >= 2:
            # Demote list parent
            r["phase2"] = {"filter_action": "drop",
                           "filter_reason": "list_parent_replaced_by_children"}
            demoted_ids.add(r["id"])
            list_parent_replaced_count += 1

            # Promote children to kept
            for vc in valid_children:
                vc["phase2"] = {"filter_action": "keep",
                                "filter_reason": "list_child_fallback"}
                vc["metadata"] = dict(vc.get("metadata", {}))
                vc["metadata"]["render_candidate"] = True
                vc["metadata"]["list_parent_replaced"] = True
                vc["metadata"]["parent_region_id"] = r["id"]
                promoted_ids.add(vc["id"])
                list_child_rendered_count += 1

    # Rebuild kept/dropped from phased (respecting promoted/demoted)
    kept_set: set[str] = set()
    dropped_set: set[str] = set()

    for r in phased:
        if r["phase2"]["filter_action"] == "keep":
            kept_set.add(r["id"])
        else:
            dropped_set.add(r["id"])

    # Demoted parents → move from kept to dropped
    for rid in demoted_ids:
        kept_set.discard(rid)
        dropped_set.add(rid)

    # Promoted children → move from dropped to kept
    for rid in promoted_ids:
        dropped_set.discard(rid)
        kept_set.add(rid)

    final_kept = [r for r in phased if r["id"] in kept_set]
    final_dropped = [r for r in phased if r["id"] in dropped_set]

    # Build report
    drop_reason_counts: dict[str, int] = {}
    for d in final_dropped:
        key = d["phase2"]["filter_reason"]
        drop_reason_counts[key] = drop_reason_counts.get(key, 0) + 1

    report: dict[str, Any] = {
        "input_region_count": len(regions),
        "kept_region_count": len(final_kept),
        "dropped_region_count": len(final_dropped),
        "drop_reason_counts": drop_reason_counts,
        "kept_ids": [r["id"] for r in final_kept],
        "dropped": [
            {
                "id": d["id"],
                "reason": d["phase2"]["filter_reason"],
                "source_type": d.get("source_type"),
                "region_type": d.get("region_type"),
            }
            for d in final_dropped
        ],
        "list_parent_replaced_count": list_parent_replaced_count,
        "list_child_rendered_count": list_child_rendered_count,
    }

    return final_kept, final_dropped, report
