"""MinerU layout.json → RawRegionIR adapter (Phase 1).

Reads ``layout.json`` from a Phase 0 manifest, converts every detected
block into a ``RegionIR`` dict, and writes the results plus debug artifacts.

Key design decisions for Phase 1:
- ``bbox_px`` stores MinerU *layout page* coordinates (not source pixels).
- Scale factors (``page_size`` → source image) live in stats and metadata.
- ``children`` is a list of child region *IDs* (strings); full child dicts
  are emitted as top-level regions.
- ``render_candidate`` / ``render_role`` metadata controls duplicate
  rendering (image-container vs image-content; list-parent vs list-child).
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from photo2slide.schema.region_ir import validate_region

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Block-type constants
# ---------------------------------------------------------------------------

MINERU_TYPE_TO_REGION_TYPE: dict[str, str] = {
    "title": "title",
    "text": "text",
    "list": "list",
    "image": "image",
    "image_caption": "caption",
    "image_body": "image",
    "table": "table",
    "table_body": "table",
    "formula": "formula",
    "header": "header",
    "footer": "footer",
}

DEFAULT_POLICY_HINT: dict[str, str] = {
    "title": "editable_text",
    "text": "editable_text",
    "list": "editable_text",
    "caption": "editable_text",
    "image": "image_asset",
    "table": "image_asset",
    "formula": "image_asset",
    "header": "filter_candidate",
    "footer": "filter_candidate",
    "unknown": "unknown",
}

CONTAINER_RAW_TYPES = {"image"}


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def _resolve_manifest_path(path_value: str, manifest_dir: Path) -> Path:
    p = Path(path_value)
    if p.is_absolute() and p.exists():
        return p
    cwd_candidate = Path.cwd() / path_value
    if cwd_candidate.exists():
        return cwd_candidate
    rel_candidate = manifest_dir / path_value
    if rel_candidate.exists():
        return rel_candidate
    return rel_candidate


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class MinerUJsonAdapterConfig:
    manifest_path: Path
    output_path: Path
    debug_dir: Path
    draw_bboxes: bool = True
    prefer_blocks: str = "preproc_blocks"

    def __post_init__(self) -> None:
        self.manifest_path = Path(self.manifest_path).resolve()
        self.output_path = Path(self.output_path)
        self.debug_dir = Path(self.debug_dir)
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        if self.prefer_blocks not in ("preproc_blocks", "para_blocks"):
            raise ValueError(
                f"prefer_blocks must be 'preproc_blocks' or 'para_blocks', "
                f"got {self.prefer_blocks!r}"
            )


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


class MinerUJsonAdapter:
    """Convert a MinerU ``layout.json`` into a list of RawRegionIR dicts."""

    def __init__(self, config: MinerUJsonAdapterConfig) -> None:
        self.config = config
        self._warnings: list[dict[str, Any]] = []
        self._counter: int = 0
        self._manifest_dir: Path | None = None
        self._child_regions: list[dict[str, Any]] = []
        self.plog = None  # optional PipelineLogger set by CLI

    # ------------------------------------------------------------------
    # Public entry point  (Fix 1: draw_bboxes before stats/warnings)
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        cfg = self.config
        plog = getattr(self, 'plog', None)

        logger.info("[mineru-json] manifest: %s", cfg.manifest_path)
        self._manifest_dir = cfg.manifest_path.parent

        if plog: plog.event("load_manifest", "start")
        manifest = self.load_manifest()
        if plog: plog.event("load_manifest", "end")

        if plog: plog.event("resolve_layout_json", "start")
        layout_path = self.resolve_layout_json_path(manifest)
        logger.info("[mineru-json] layout_json: %s", layout_path)
        if plog: plog.event("resolve_layout_json", "end", path=str(layout_path))

        if plog: plog.event("load_layout_json", "start")
        layout = self.load_layout_json(layout_path)
        if plog: plog.event("load_layout_json", "end")

        pages = layout.get("pdf_info", [])
        psize_list = pages[0].get("page_size") if pages else None
        page_size: tuple[float, float] | None = None
        if isinstance(psize_list, list) and len(psize_list) == 2:
            page_size = (float(psize_list[0]), float(psize_list[1]))

        # ---- 1. Convert ----------------------------------------------------
        if plog: plog.event("convert_regions", "start")
        regions = self.convert_layout_to_regions(layout, manifest)
        logger.info("[mineru-json] regions: %d", len(regions))
        if plog: plog.event("convert_regions", "end", count=len(regions))

        if plog: plog.event("write_regions", "start")
        from photo2slide.schema.region_ir import dump_regions
        dump_regions(regions, cfg.output_path)
        if plog: plog.event("write_regions", "end", path=str(cfg.output_path))

        # ---- 2. Draw bboxes (before stats, so warnings are included) -------
        if cfg.draw_bboxes:
            if plog: plog.event("draw_raw_bboxes", "start")
            self._try_draw_bboxes(manifest, page_size)
            if plog: plog.event("draw_raw_bboxes", "end")

        # ---- 3. Build stats (after draw bbox, captures all warnings) ------
        if plog: plog.event("write_stats", "start")
        stats = self.build_stats(regions, manifest, layout_path, page_size)
        self._write_json(cfg.debug_dir / "01_adapter_stats.json", stats)
        if plog: plog.event("write_stats", "end")

        # ---- 4. Flush warnings (last, captures everything) -----------------
        if plog: plog.event("write_warnings", "start")
        self._flush_warnings(cfg.debug_dir / "01_adapter_warnings.jsonl")
        if plog: plog.event("write_warnings", "end", count=len(self._warnings))

        return {
            "regions_path": str(cfg.output_path),
            "stats_path": str(cfg.debug_dir / "01_adapter_stats.json"),
            "warnings_path": str(cfg.debug_dir / "01_adapter_warnings.jsonl"),
            **stats,
        }

    def _try_draw_bboxes(
        self, manifest: dict[str, Any], page_size: tuple[float, float] | None
    ) -> None:
        """Draw bbox overlay, emitting warnings into self._warnings if it fails."""
        cfg = self.config
        source_img = self._resolve_source_image(manifest)
        bbox_out = cfg.debug_dir / "08_bboxes_raw.png"

        if not source_img or not source_img.exists():
            self._add_warning(
                "source_image_not_found",
                f"Source image not found; skipped bbox overlay",
                source_image=str(source_img),
                manifest_path=str(cfg.manifest_path),
            )
            return

        try:
            from photo2slide.debug.draw_bboxes import draw_region_bboxes
            draw_region_bboxes(source_img, cfg.output_path, bbox_out, page_size=page_size)
            logger.info("[mineru-json] bboxes: %s", bbox_out)
        except Exception as exc:
            self._add_warning(
                "draw_bboxes_failed",
                str(exc),
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # Manifest / layout loading
    # ------------------------------------------------------------------

    def load_manifest(self) -> dict[str, Any]:
        if not self.config.manifest_path.exists():
            raise FileNotFoundError(f"Manifest not found: {self.config.manifest_path}")
        return json.loads(self.config.manifest_path.read_text(encoding="utf-8"))

    @property
    def manifest_dir(self) -> Path:
        if self._manifest_dir is None:
            self._manifest_dir = self.config.manifest_path.parent
        return self._manifest_dir

    def resolve_layout_json_path(self, manifest: dict[str, Any]) -> Path:
        outputs = manifest.get("outputs", {})
        mdir = self.manifest_dir

        middle = outputs.get("middle_json")
        if middle:
            candidate = _resolve_manifest_path(middle, mdir)
            if candidate.exists():
                return candidate

        primary = outputs.get("primary_json")
        if primary:
            candidate = _resolve_manifest_path(primary, mdir)
            self._add_warning(
                "layout_fallback",
                f"middle_json not found; falling back to primary_json: {primary}",
            )
            return candidate

        for jf in outputs.get("json_files", []):
            name = Path(jf).name.lower()
            if "layout" in name or "middle" in name:
                candidate = _resolve_manifest_path(jf, mdir)
                self._add_warning(
                    "layout_fallback",
                    f"middle_json not found; using json_files match: {jf}",
                )
                return candidate

        raise FileNotFoundError("Cannot resolve layout JSON path from manifest.")

    def load_layout_json(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            raise FileNotFoundError(f"Layout JSON not found: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Core conversion
    # ------------------------------------------------------------------

    def convert_layout_to_regions(
        self, layout: dict[str, Any], manifest: dict[str, Any]
    ) -> list[dict[str, Any]]:
        self._counter = 0
        self._child_regions = []
        regions: list[dict[str, Any]] = []
        pages = layout.get("pdf_info", [])

        for page_idx, page in enumerate(pages):
            page_size: list[float] | None = page.get("page_size")

            # Fix 4: _resolve_blocks returns (list, actual_block_key)
            blocks, block_key = self._resolve_blocks(page)
            if not blocks:
                self._add_warning(
                    "no_blocks_found",
                    f"No blocks found for page {page_idx} "
                    f"(prefer={self.config.prefer_blocks})",
                    page_idx=page_idx,
                )
                continue

            layout_json_path = self.resolve_layout_json_path(manifest)

            for bi, block in enumerate(blocks):
                path_prefix = f"pdf_info/{page_idx}/{block_key}"
                region = self.convert_block(
                    block, page_idx,
                    mineru_path=f"{path_prefix}/{bi}",
                    manifest=manifest,
                    layout_json_path=layout_json_path,
                    page_size=page_size,
                    is_child=False,
                    parent_raw_type=None,
                )
                if region is None:
                    continue

                regions.append(region)
                for child_dict in self._child_regions:
                    regions.append(child_dict)
                self._child_regions = []

        return regions

    # Fix 4: returns (list_of_blocks, actual_block_key)
    def _resolve_blocks(self, page: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        """Return ``(blocks, block_key)`` where *block_key* is the actual key used.
        Falls back from *prefer_blocks* to the alternate if needed, emitting a
        ``fallback_blocks`` warning."""
        prefer = self.config.prefer_blocks
        alt = "para_blocks" if prefer == "preproc_blocks" else "preproc_blocks"

        blocks = page.get(prefer)
        if blocks:
            return blocks, prefer

        self._add_warning(
            "fallback_blocks",
            f"{prefer} not found; falling back to {alt}",
            from_key=prefer,
            to_key=alt,
        )
        return page.get(alt, []), alt

    # ------------------------------------------------------------------
    # Single block conversion
    # ------------------------------------------------------------------

    def convert_block(
        self,
        block: dict[str, Any],
        page_idx: int,
        mineru_path: str,
        manifest: dict[str, Any],
        layout_json_path: Path,
        page_size: list[float] | None = None,
        is_child: bool = False,
        parent_raw_type: str | None = None,
    ) -> dict[str, Any] | None:
        raw_type = block.get("type", "unknown")
        region_type = MINERU_TYPE_TO_REGION_TYPE.get(raw_type, "unknown")

        # -- bbox ---------------------------------------------------------
        bbox = self.extract_bbox(block)
        if bbox is None:
            self._add_warning(
                "missing_bbox",
                f"Block {raw_type!r} at {mineru_path} has no valid bbox",
                mineru_path=mineru_path,
            )
            return None
        if not self._validate_bbox(bbox):
            self._add_warning(
                "invalid_bbox",
                f"Block {raw_type!r} at {mineru_path} has invalid bbox {bbox}",
                mineru_path=mineru_path,
            )
            return None

        # -- ID ------------------------------------------------------------
        self._counter += 1
        rid = f"r_{self._counter:04d}"

        # -- render_role / render_candidate --------------------------------
        is_image_container = (raw_type == "image" and not is_child)
        is_list_child = (is_child and parent_raw_type == "list")

        if is_image_container:
            render_role = "container"
            render_candidate = False
        elif is_list_child:
            render_role = "text_child"
            render_candidate = False
        elif raw_type == "image_caption":
            render_role = "caption"
            render_candidate = True
        elif raw_type == "image_body":
            render_role = "content"
            render_candidate = True
        elif region_type in ("header", "footer"):
            render_role = "text"
            render_candidate = False
        elif region_type in ("title", "text", "list"):
            render_role = "text"
            render_candidate = True
        elif region_type in ("table", "formula"):
            render_role = "content"
            render_candidate = True
        elif region_type == "image":
            render_role = "content"
            render_candidate = True
        else:
            render_role = "unknown"
            render_candidate = False

        # -- text ----------------------------------------------------------
        text = self.extract_text(block)

        if is_image_container:
            text = None
        elif raw_type == "image_body":
            text = None

        # -- metadata ------------------------------------------------------
        metadata: dict[str, Any] = {
            "mineru_index": block.get("index", self._counter - 1),
            "mineru_path": mineru_path,
            "raw_block_type": raw_type,
            "policy_hint": DEFAULT_POLICY_HINT.get(region_type, "unknown"),
            "render_role": render_role,
            "render_candidate": render_candidate,
            "is_child": is_child,
            "bbox_coord_space": "mineru_page",
            "bbox_semantics": (
                "bbox_px stores MinerU layout page coordinates, "
                "not original source image pixels"
            ),
        }

        if page_size:
            metadata["page_size"] = [float(page_size[0]), float(page_size[1])]

        for key in ("level", "sub_type", "angle", "merge_prev"):
            if key in block:
                metadata[key] = block[key]

        line_count, span_count = self._count_lines_spans(block)
        metadata["raw_text_sources"] = self._detect_text_source(block)
        metadata["line_count"] = line_count
        metadata["span_count"] = span_count

        # -- children -------------------------------------------------------
        child_ids: list[str] = []
        child_blocks = block.get("blocks") or []

        for ci, child in enumerate(child_blocks):
            child_path = f"{mineru_path}/blocks/{ci}"
            child_region = self.convert_block(
                child, page_idx, child_path,
                manifest=manifest,
                layout_json_path=layout_json_path,
                page_size=page_size,
                is_child=True,
                parent_raw_type=raw_type,
            )
            if child_region is not None:
                child_region.setdefault("metadata", {})["parent_id"] = rid
                child_ids.append(child_region["id"])
                self._child_regions.append(child_region)

        # -- asset ----------------------------------------------------------
        asset = None
        if not is_image_container:
            image_path_raw = self._extract_image_path(block)
            if image_path_raw:
                # Fix 3: pass mineru_path for asset_not_found warning
                asset = self.resolve_asset_path(
                    image_path_raw, manifest, layout_json_path,
                    mineru_path=mineru_path,
                )
                if asset:
                    metadata["image_path"] = image_path_raw

        # -- Mermaid / table_html ------------------------------------------
        if raw_type in ("image_body", "image"):
            mermaid = self._extract_mermaid(block)
            if mermaid:
                metadata["mermaid"] = mermaid
                metadata["raw_content"] = mermaid
            if text and text.strip().startswith("```mermaid"):
                metadata["raw_content"] = text.strip()
                if raw_type == "image_body":
                    text = None

        if raw_type == "table_body":
            # Only warn for actual table_body nodes (not parent "table" containers)
            html = (block.get("html") or block.get("table_html")
                    or self._extract_table_html(block))
            if html:
                metadata["table_html"] = html
                metadata["has_table_html"] = True
            has_img = bool(block.get("image_path") or self._extract_image_path(block))
            if has_img:
                metadata["has_asset_image"] = True
                metadata["asset_source"] = "mineru_table_body_image"
            if not has_img and not html:
                self._add_warning(
                    "table_body_without_image_asset",
                    f"table_body at {mineru_path} has no image_path and no html",
                    mineru_path=mineru_path,
                )
        elif raw_type == "table":
            # Parent table — just preserve html if present
            html = block.get("html") or block.get("table_html") or self._extract_table_html(block)
            if html:
                metadata["table_html"] = html
                metadata["has_table_html"] = True

        # -- unknown --------------------------------------------------------
        if region_type == "unknown":
            self._add_warning(
                "unknown_block_type",
                f"Unknown MinerU block type {raw_type!r} at {mineru_path}",
                source_type=raw_type,
                mineru_path=mineru_path,
            )
            render_candidate = False
            metadata["render_candidate"] = False

        region: dict[str, Any] = {
            "id": rid,
            "page_idx": page_idx,
            "source": "mineru",
            "source_type": raw_type,
            "region_type": region_type,
            "bbox_px": bbox,
            "text": text,
            "children": child_ids,
            "asset": asset,
            "confidence": None,
            "metadata": metadata,
        }

        return region

    # ------------------------------------------------------------------
    # BBox helpers
    # ------------------------------------------------------------------

    def extract_bbox(self, block: dict[str, Any]) -> list[float] | None:
        bbox = block.get("bbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            try:
                return [float(v) for v in bbox]
            except (TypeError, ValueError):
                return None
        if "poly" in block:
            self._add_warning("unsupported_bbox", "poly bbox not yet supported")
        if "position" in block:
            self._add_warning("unsupported_bbox", "position bbox not yet supported")
        return None

    @staticmethod
    def _validate_bbox(bbox: list[float]) -> bool:
        return bbox[0] < bbox[2] and bbox[1] < bbox[3]

    # ------------------------------------------------------------------
    # Text extraction
    # ------------------------------------------------------------------

    def extract_text(self, block: dict[str, Any]) -> str | None:
        direct = block.get("text") or block.get("content")
        if direct:
            return str(direct)
        text = self._text_from_lines(block.get("lines"))
        if text:
            return text
        text = self._text_from_spans(block.get("spans"))
        if text:
            return text
        child_blocks = block.get("blocks") or []
        if child_blocks:
            parts = [ct for child in child_blocks if (ct := self.extract_text(child))]
            return "\n".join(parts) if parts else None
        return None

    @staticmethod
    def _text_from_lines(lines: list[dict[str, Any]] | None) -> str | None:
        if not lines:
            return None
        line_texts = []
        for line in lines:
            st = MinerUJsonAdapter._text_from_spans(line.get("spans"))
            if st:
                line_texts.append(st)
        return "\n".join(line_texts) if line_texts else None

    @staticmethod
    def _text_from_spans(spans: list[dict[str, Any]] | None) -> str | None:
        if not spans:
            return None
        parts = [str(span.get("content") or span.get("text") or "") for span in spans]
        result = "".join(parts).strip()
        return result or None

    @staticmethod
    def _count_lines_spans(block: dict[str, Any]) -> tuple[int, int]:
        lines = block.get("lines") or []
        lc = len(lines)
        sc = sum(len(line.get("spans") or []) for line in lines)
        top_spans = block.get("spans") or []
        sc += len(top_spans)
        if top_spans and lc == 0:
            lc = 1
        return lc, sc

    @staticmethod
    def _detect_text_source(block: dict[str, Any]) -> list[str]:
        sources = []
        if block.get("text") or block.get("content"):
            sources.append("block.text")
        if block.get("lines"):
            sources.append("lines.spans.content")
        elif block.get("spans"):
            sources.append("spans.content")
        return sources

    # ------------------------------------------------------------------
    # Image / asset helpers
    # ------------------------------------------------------------------

    def _extract_image_path(self, block: dict[str, Any]) -> str | None:
        direct = block.get("image_path")
        if direct:
            return str(direct)
        for span in block.get("spans", []):
            ip = span.get("image_path")
            if ip:
                return str(ip)
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                ip = span.get("image_path")
                if ip:
                    return str(ip)
        return None

    def _extract_mermaid(self, block: dict[str, Any]) -> str | None:
        for span in block.get("spans", []):
            content = span.get("content") or ""
            if content.strip().startswith("```mermaid"):
                return content.strip()
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                content = span.get("content") or ""
                if content.strip().startswith("```mermaid"):
                    return content.strip()
        return None

    def _extract_table_html(self, block: dict[str, Any]) -> str | None:
        """Extract <table>...</table> HTML content from table/table_body spans."""
        for span in block.get("spans", []):
            content = span.get("content") or ""
            if "<table" in content.lower() or "<td" in content.lower():
                return content.strip()
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                content = span.get("content") or ""
                if "<table" in content.lower() or "<td" in content.lower():
                    return content.strip()
        return None

    # Fix 3: resolve_asset_path accepts mineru_path and writes warning on miss
    def resolve_asset_path(
        self,
        image_path: str | None,
        manifest: dict[str, Any],
        layout_json_path: Path,
        mineru_path: str | None = None,
    ) -> dict[str, Any] | None:
        if not image_path:
            return None

        mdir = self.manifest_dir
        run_dir_str = str(mdir)
        outputs = manifest.get("outputs", {})
        extract_rel = outputs.get("extract_dir", "extracted")
        extract_dir = mdir / extract_rel

        base = {
            "kind": "image",
            "base_dir": run_dir_str,
            "original_image_path": image_path,
        }

        # URL → no local file; don't warn, this is expected
        if image_path.startswith("http://") or image_path.startswith("https://"):
            return {**base, "path": None, "abs_path": None, "exists": False, "url": image_path}

        candidates: list[Path] = [
            extract_dir / image_path,
            extract_dir / "images" / image_path,
            layout_json_path.parent / image_path,
            layout_json_path.parent / "images" / image_path,
        ]

        basename = Path(image_path).name
        for af in outputs.get("asset_files", []):
            if Path(af).name == basename:
                candidates.append(_resolve_manifest_path(af, mdir))

        searched: list[str] = []
        for cand in candidates:
            searched.append(str(cand))
            try:
                if cand.exists():
                    abs_path = str(cand.resolve())
                    try:
                        rel_path = str(cand.resolve().relative_to(mdir.resolve()))
                    except ValueError:
                        rel_path = str(cand.resolve())
                    return {**base, "path": rel_path, "abs_path": abs_path, "exists": True}
            except Exception:
                continue

        # Fix 3: write asset_not_found warning with searched paths
        self._add_warning(
            "asset_not_found",
            f"Image asset {image_path!r} not found",
            image_path=image_path,
            mineru_path=mineru_path,
            searched_paths=searched,
        )

        return {
            **base,
            "path": None,
            "abs_path": None,
            "exists": False,
            "missing_reason": "asset_not_found",
        }

    # ------------------------------------------------------------------
    # Stats  (Fix 2: counts from warnings, not regions)
    # ------------------------------------------------------------------

    def _warning_type_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for w in self._warnings:
            wt = w.get("type", "unknown")
            counts[wt] = counts.get(wt, 0) + 1
        return counts

    def build_stats(
        self,
        regions: list[dict[str, Any]],
        manifest: dict[str, Any],
        layout_path: Path,
        page_size: tuple[float, float] | None,
    ) -> dict[str, Any]:
        type_histogram: dict[str, int] = {}
        editable_text_count = 0
        non_empty_text_count = 0
        render_candidate_count = 0
        image_asset_count = 0
        table_asset_region_count = 0
        all_asset_region_count = 0
        list_parent_count = 0
        list_child_count = 0
        image_container_count = 0
        image_content_count = 0
        caption_count = 0
        # Regions-level bbox count (for reference only)
        regions_missing_bbox = 0

        table_body_count = 0
        table_body_kept_count = 0
        table_body_dropped_count = 0
        unknown_block_types: list[str] = []

        src_w, src_h = 0, 0
        source_img = self._resolve_source_image(manifest)
        if source_img and source_img.exists():
            from PIL import Image
            try:
                img = Image.open(source_img)
                src_w, src_h = img.size
            except Exception:
                pass

        for r in regions:
            rt = r.get("region_type", "unknown")
            type_histogram[rt] = type_histogram.get(rt, 0) + 1

            meta = r.get("metadata", {})
            role = meta.get("render_role", "?")
            rc = meta.get("render_candidate", False)

            if rc is True:
                render_candidate_count += 1

            if r.get("text"):
                non_empty_text_count += 1

            if rc and rt in ("title", "text", "list", "caption"):
                editable_text_count += 1

            if rc and rt == "image" and role == "content":
                asset = r.get("asset")
                if asset and asset.get("exists"):
                    image_asset_count += 1

            # P1: total asset count + table_asset count
            if rc and role == "content":
                asset = r.get("asset")
                if asset and asset.get("exists"):
                    all_asset_region_count += 1
                    if rt == "table":
                        table_asset_region_count += 1

            if rt == "list":
                list_parent_count += 1
            if meta.get("is_child") and role == "text_child":
                list_child_count += 1
            if rt == "image" and role == "container":
                image_container_count += 1
            if rt == "image" and role == "content":
                image_content_count += 1
            if rt == "caption":
                caption_count += 1

            # table_body tracking
            st = r.get("source_type", "")
            if st == "table_body":
                table_body_count += 1
                if meta.get("render_candidate"):
                    table_body_kept_count += 1
                else:
                    table_body_dropped_count += 1

            # unknown_block_types
            raw_bt = meta.get("raw_block_type", "unknown")
            if rt == "unknown" and raw_bt not in unknown_block_types:
                unknown_block_types.append(raw_bt)

            if not r.get("bbox_px"):
                regions_missing_bbox += 1

        # Fix 2: counts come from warning types, not regions
        wc = self._warning_type_counts()

        pages = json.loads(layout_path.read_text(encoding="utf-8")).get("pdf_info", [])

        scale_info: dict[str, Any] = {}
        if page_size and src_w > 0:
            pw, ph = page_size
            scale_info = {
                "scale_x": src_w / pw if pw > 0 else 1.0,
                "scale_y": src_h / ph if ph > 0 else 1.0,
            }

        stats: dict[str, Any] = {
            "ok": True,
            "manifest_path": str(self.config.manifest_path),
            "layout_json": str(layout_path),
            "total_regions": len(regions),
            "type_histogram": type_histogram,
            "editable_text_region_count": editable_text_count,
            "non_empty_text_field_count": non_empty_text_count,
            "render_candidate_count": render_candidate_count,
            "image_asset_region_count": image_asset_count,
            "table_asset_region_count": table_asset_region_count,
            "asset_region_count": all_asset_region_count,
            "list_parent_count": list_parent_count,
            "list_child_count": list_child_count,
            "image_container_count": image_container_count,
            "image_content_count": image_content_count,
            "caption_count": caption_count,
            # Fix 2: from warnings
            "missing_bbox_count": wc.get("missing_bbox", 0),
            "invalid_bbox_count": wc.get("invalid_bbox", 0),
            "missing_asset_count": wc.get("asset_not_found", 0),
            "unknown_block_count": wc.get("unknown_block_type", 0),
            "unknown_block_types": unknown_block_types,
            "table_body_count": table_body_count,
            "table_body_kept_count": table_body_kept_count,
            "table_body_dropped_count": table_body_dropped_count,
            "visual_structure_risk": (table_body_dropped_count > 0 or len(unknown_block_types) > 0),
            "regions_missing_bbox_count": regions_missing_bbox,
            "warning_count": len(self._warnings),
            "warning_type_counts": wc,
            "page_count": len(pages),
        }

        if page_size:
            stats["coord_space"] = "mineru_page"
            stats["page_size"] = [page_size[0], page_size[1]]
            stats["source_image_size"] = [src_w, src_h]
            if scale_info:
                stats["bbox_scale_to_source"] = scale_info

        return stats

    # ------------------------------------------------------------------
    # Source image resolution
    # ------------------------------------------------------------------

    def _resolve_source_image(self, manifest: dict[str, Any]) -> Path | None:
        mdir = self.manifest_dir
        input_rel = manifest.get("input", {}).get("path")
        if input_rel:
            candidate = _resolve_manifest_path(input_rel, mdir)
            if candidate.exists():
                return candidate
        file_name = manifest.get("input", {}).get("file_name")
        if file_name:
            for loc in [
                mdir / "input" / file_name,
                mdir / ".." / ".." / "Raw_photos" / file_name,
                mdir / file_name,
            ]:
                try:
                    if loc.resolve().exists():
                        return loc.resolve()
                except Exception:
                    continue
        return None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _add_warning(self, wtype: str, message: str, **extra: Any) -> None:
        entry: dict[str, Any] = {
            "timestamp": time.time(),
            "level": "warning",
            "type": wtype,
            "message": message,
            **extra,
        }
        self._warnings.append(entry)
        logger.warning("[mineru-json] %s: %s", wtype, message)

    def _flush_warnings(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for entry in self._warnings:
                f.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")

    def _write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(data, indent=2, default=str, ensure_ascii=False),
            encoding="utf-8",
        )
