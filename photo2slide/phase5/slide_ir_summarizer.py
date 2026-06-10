"""Phase 5A: Summarise SlideIR into a compact context for VLM prompts.

Produces a minimal JSON summary — only element-level metadata needed
for visual primitive proposal (position, kind, text snippet, forbidden
regions).  Full OCR children, asset paths, table HTML, and debug
metadata are stripped.
"""

from __future__ import annotations

from typing import Any

# Fields we keep per element
KEPT_FIELDS = {
    "element_id": True, "id": True,
    "kind": True,
    "role": True,
    "text": True,           # truncated later
    "bbox": True,
    "asset_type": True,
    "is_forbidden_region": True,
    "z_order": True,
}

MAX_TEXT_LEN = 80


def summarise_slide_ir_for_vlm(
    slide_ir: dict[str, Any],
    *,
    max_text_len: int = MAX_TEXT_LEN,
) -> list[dict[str, Any]]:
    """Return a compact list of element summaries suitable for VLM context.

    Each element entry preserves only the fields declared in *KEPT_FIELDS*,
    and ``text`` is truncated to *max_text_len* characters.

    Forbidden regions (image assets, table assets, formula assets, large
    diagrams) are explicitly marked ``is_forbidden_region: true`` to guide
    the VLM away from redrawing their internals.
    """
    elements = slide_ir.get("elements", [])
    summary: list[dict[str, Any]] = []

    for el in elements:
        entry: dict[str, Any] = {}

        # Identity
        eid = el.get("id") or el.get("element_id") or "?"
        entry["element_id"] = eid

        # Kind
        kind = el.get("kind", "unknown")
        entry["kind"] = kind

        # Role (if present)
        role = el.get("metadata", {}).get("region_type") or el.get("role")
        if role:
            entry["role"] = role

        # Text snippet (truncated)
        text = el.get("text", "")
        if isinstance(text, str) and text.strip():
            entry["text"] = text.strip()[:max_text_len]

        # Bounding box
        bbox = el.get("bbox")
        if bbox and isinstance(bbox, dict):
            entry["bbox_px"] = _bbox_to_px_dict(bbox)

        # Asset type
        atype = el.get("asset_type") or el.get("metadata", {}).get("asset_type")
        if atype:
            entry["asset_type"] = atype

        # Forbidden region detection
        is_forbidden = _is_forbidden_region(el)
        if is_forbidden:
            entry["is_forbidden_region"] = True

        # Z-order
        z = el.get("z_order")
        if z is not None:
            entry["z_order"] = int(z)

        summary.append(entry)

    return summary


def _bbox_to_px_dict(bbox: dict[str, float]) -> dict[str, float]:
    """Return bbox as {"x": …, "y": …, "w": …, "h": …} limited to 4 decimals."""
    return {
        "x": round(float(bbox.get("x", 0)), 4),
        "y": round(float(bbox.get("y", 0)), 4),
        "w": round(float(bbox.get("w", 0)), 4),
        "h": round(float(bbox.get("h", 0)), 4),
    }


def _is_forbidden_region(el: dict[str, Any]) -> bool:
    """Return True if *el* represents a region the VLM must NOT redraw."""
    kind = el.get("kind", "")
    if kind in ("image",):
        return True

    meta = el.get("metadata", {})
    region_type = meta.get("region_type", "") or el.get("role", "")
    asset_type = el.get("asset_type") or meta.get("asset_type", "")

    if region_type in ("table", "formula", "diagram", "chart"):
        return True
    if asset_type in ("table_asset", "formula_asset", "image_asset"):
        return True

    return False
