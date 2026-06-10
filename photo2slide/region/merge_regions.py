"""Step 4: Region merge / final render selection."""

from __future__ import annotations

from typing import Any


def merge_regions(
    regions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """v1 merge: no actual merging.  Just finalise the keep list.

    Returns ``(merged, merge_report)``.
    """
    # Current regions = post-filter kept list.
    # v1 keeps everything as-is (render_candidate decisions handled in
    # filter stage).  No merging of adjacent text boxes, caption+image, etc.

    kept = list(regions)  # shallow copy

    report: dict[str, Any] = {
        "input_region_count": len(regions),
        "output_region_count": len(kept),
        "merge_actions": [],
        "kept_policy": {
            "list_parent": "keep",
            "list_child": "drop_before_merge",
            "image_body": "keep",
            "image_container": "drop_before_merge",
            "caption": "keep",
            "title": "keep",
            "text": "keep",
        },
    }

    return kept, report
