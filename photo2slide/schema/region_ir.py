"""RegionIR schema — the canonical intermediate representation for a single
detected region on a slide page.

Every region represents one logical element (title, text block, image, etc.)
extracted from a MinerU layout or other upstream source.

Usage::

    from photo2slide.schema.region_ir import RegionIR, validate_region, dump_regions, load_regions

    regions = load_regions(path)
    for r in regions:
        errors = validate_region(r)
        if errors:
            ...
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------


@dataclass
class RegionIR:
    """One region extracted from a document page."""

    id: str
    page_idx: int
    source: str                          # e.g. "mineru"
    source_type: str                     # original block type from source
    region_type: str                     # canonical type: title, text, image, ...
    bbox_px: list[float]                 # [x0, y0, x1, y1] in pixel coords
    text: str | None = None
    children: list[dict[str, Any]] = field(default_factory=list)
    asset: dict[str, Any] | None = None
    confidence: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_region(region: dict[str, Any]) -> list[str]:
    """Return a list of validation error messages for *region*.

    An empty list means the region is valid.
    """
    errors: list[str] = []

    # id
    if not region.get("id"):
        errors.append("id is required")

    # page_idx
    if not isinstance(region.get("page_idx"), int):
        errors.append("page_idx must be int")

    # source
    if not region.get("source"):
        errors.append("source is required")

    # source_type
    if not region.get("source_type"):
        errors.append("source_type is required")

    # region_type
    if not region.get("region_type"):
        errors.append("region_type is required")

    # bbox_px
    bbox = region.get("bbox_px")
    if not isinstance(bbox, list) or len(bbox) != 4:
        errors.append(f"bbox_px must be [x0, y0, x1, y1], got {bbox!r}")
    else:
        x0, y0, x1, y1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
        if x0 >= x1:
            errors.append(f"bbox_px: x0 ({x0}) must be < x1 ({x1})")
        if y0 >= y1:
            errors.append(f"bbox_px: y0 ({y0}) must be < y1 ({y1})")

    # children
    if not isinstance(region.get("children"), list):
        errors.append("children must be a list")

    # metadata
    if not isinstance(region.get("metadata"), dict):
        errors.append("metadata must be a dict")

    return errors


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def dump_regions(regions: list[dict[str, Any]], output_path: Path) -> None:
    """Write *regions* to *output_path* as JSON."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(regions, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )


def load_regions(path: Path) -> list[dict[str, Any]]:
    """Read regions from a JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON array in {path}, got {type(data).__name__}")
    return data
