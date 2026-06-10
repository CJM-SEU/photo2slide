"""Step 5: Assign render policy to each final region."""

from __future__ import annotations

from typing import Any


def assign_render_policy(region: dict[str, Any]) -> str:
    """Return a render policy string for a region.

    Policies:
    - ``editable_text`` — title, text, list, caption blocks
    - ``image_asset``    — image_body blocks with asset
    - ``drop``           — should have been filtered already
    - ``debug_only``     — unknown / debug regions
    """
    meta = region.get("metadata", {})
    rt = region.get("region_type", "unknown")
    role = meta.get("render_role", "?")

    if rt in ("title", "text", "list", "caption"):
        return "editable_text"
    elif rt in ("image", "table", "formula") and role == "content":
        asset = region.get("asset")
        if asset and asset.get("exists"):
            return "image_asset"
        return "debug_only"
    elif rt in ("header", "footer"):
        return "drop"
    elif rt == "unknown":
        return "debug_only"
    return "debug_only"


def assign_policies(regions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add ``render_policy`` field to each region."""
    result: list[dict[str, Any]] = []
    for r in regions:
        r_copy = dict(r)
        r_copy["render_policy"] = assign_render_policy(r)
        result.append(r_copy)
    return result
