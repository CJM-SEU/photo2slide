"""Phase 3: SlideIR → editable 16:9 PPTX Renderer.

Reads ``05_slide_ir.json`` and produces a deterministic, editable PPTX
with textboxes and image pictures at the positions given by SlideIR.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN, MSO_AUTO_SIZE
from pptx.enum.shapes import MSO_SHAPE
from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn

from photo2slide.render.pptx_units import (
    inch_to_emu, bbox_to_emu, estimate_font_size_pt,
    GLOBAL_MAX_FONT_PT, GLOBAL_MIN_FONT_PT,
)
from photo2slide.schema.slide_ir import validate_slide_ir

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Color helpers
# ---------------------------------------------------------------------------


def normalize_hex_color(color: str | None) -> str | None:
    """Normalize a hex color string to ``#RRGGBB`` (uppercase).

    Handles ``#RGB`` → ``#RRGGBB`` expansion.  Returns None on invalid input.
    """
    if not color or not isinstance(color, str):
        return None
    c = color.strip()
    if not c.startswith("#"):
        c = "#" + c
    if len(c) == 4:  # #RGB
        r, g, b = c[1], c[2], c[3]
        c = f"#{r}{r}{g}{g}{b}{b}"
    if len(c) == 7 and all(ch in "0123456789ABCDEFabcdef" for ch in c[1:]):
        return c.upper()
    return None


def parse_hex_to_rgb(color: str | None) -> tuple[int, int, int] | None:
    """Return ``(r, g, b)`` from a normalized hex color, or None on failure."""
    c = normalize_hex_color(color)
    if not c:
        return None
    try:
        return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SLIDE_ASPECT = 16.0 / 9.0
ASPECT_TOLERANCE = 1e-3
DEFAULT_MARGIN_INCH = 0.02
MARGIN_TOP_INCH = 0.01
MARGIN_BOTTOM_INCH = 0.01


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class PptxRenderConfig:
    slide_ir_path: Path
    manifest_path: Path | None = None
    output_path: Path = field(default_factory=lambda: Path("outputs/reconstructed.pptx"))
    debug_dir: Path = field(default_factory=lambda: Path("outputs/debug"))
    allow_non_16_9: bool = False
    default_font_face: str = "Arial"
    default_font_size: float | None = None
    render_background: bool = True
    image_fit_mode: str = "contain"  # v8.3: contain | stretch

    def __post_init__(self) -> None:
        self.slide_ir_path = Path(self.slide_ir_path).resolve()
        self.output_path = Path(self.output_path)
        self.debug_dir = Path(self.debug_dir)
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        if self.manifest_path:
            self.manifest_path = Path(self.manifest_path).resolve()


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------


class PptxRenderer:
    """Deterministic SlideIR → PPTX renderer.

    If *plog* (PipelineLogger) is provided, granular per-step and
    per-element events are written to it.
    """

    def __init__(self, config: PptxRenderConfig) -> None:
        self.config = config
        self._warnings: list[dict[str, Any]] = []
        self._element_results: list[dict[str, Any]] = []
        self._manifest_dir: Path | None = None
        self._validation_errors: list[str] = []
        self.plog = None  # set by CLI after construction

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        cfg = self.config
        plog = getattr(self, 'plog', None)

        logger.info("[render] slide_ir: %s", cfg.slide_ir_path)

        # 1. Load & validate
        if plog: plog.event("load_slide_ir", "start")
        t0 = time.perf_counter()
        slide_ir = self.load_slide_ir()
        if plog: plog.event("load_slide_ir", "end",
                            duration_ms=round((time.perf_counter()-t0)*1000, 2))

        # 2. Load manifest (optional)
        if plog: plog.event("load_manifest", "start")
        t0 = time.perf_counter()
        manifest = None
        if cfg.manifest_path and cfg.manifest_path.exists():
            manifest = json.loads(cfg.manifest_path.read_text(encoding="utf-8"))
            self._manifest_dir = cfg.manifest_path.parent
        if plog: plog.event("load_manifest", "end",
                            duration_ms=round((time.perf_counter()-t0)*1000, 2),
                            has_manifest=manifest is not None)

        slide = slide_ir["slide"]
        elements = slide_ir.get("elements", [])

        # 3. Validate
        if plog: plog.event("validate_slide_ir", "start")
        t0 = time.perf_counter()
        self._validation_errors = validate_slide_ir(slide_ir)
        if self.config.allow_non_16_9:
            self._validation_errors = [e for e in self._validation_errors if "aspect ratio" not in e]
        if self._validation_errors:
            raise ValueError(f"SlideIR validation failed: {'; '.join(self._validation_errors)}")
        if not self.config.allow_non_16_9:
            w = float(slide["width"]); h = float(slide["height"])
            if abs(w/h - SLIDE_ASPECT) > ASPECT_TOLERANCE:
                raise ValueError(f"Slide not 16:9 ({w}x{h})")
        if plog: plog.event("validate_slide_ir", "end",
                            duration_ms=round((time.perf_counter()-t0)*1000, 2),
                            errors=len(self._validation_errors))

        # 4. Create presentation
        if plog: plog.event("create_presentation", "start")
        t0 = time.perf_counter()
        prs = self.create_presentation(slide)
        if plog: plog.event("create_presentation", "end",
                            duration_ms=round((time.perf_counter()-t0)*1000, 2))

        # 5. Render slide
        s = prs.slides.add_slide(prs.slide_layouts[6])
        if plog: plog.event("render_background", "start")
        t0 = time.perf_counter()
        self._render_background(s, slide_ir)
        if plog: plog.event("render_background", "end",
                            duration_ms=round((time.perf_counter()-t0)*1000, 2))

        self._element_results = []
        text_count = 0
        image_count = 0
        shape_count = 0
        failed_shape_count = 0
        unsupported_shape_count = 0
        style_warning_count = 0
        shape_type_histogram: dict[str, int] = {}
        missing_asset = 0
        failed = 0
        font_sizes: list[float] = []
        large_font_count = 0
        overflow_risk_count = 0

        if plog: plog.event("render_elements", "start", count=len(elements))

        for element in elements:
            kind = element.get("kind", "text")
            eid = element.get("id", "?")
            try:
                if kind == "text":
                    if plog: plog.event("render_text_element", "start", element_id=eid)
                    et0 = time.perf_counter()
                    result, font_size, font_debug = self._render_text_element(s, element)
                    text_count += 1
                    if font_size is not None:
                        font_sizes.append(font_size)
                        if font_size > GLOBAL_MAX_FONT_PT:
                            large_font_count += 1
                    is_list = font_debug.get("is_list", False) if font_debug else False
                    is_long = font_debug.get("is_long_text", False) if font_debug else False
                    is_title = font_debug.get("is_title", False) if font_debug else False
                    if font_size is not None and (
                        (is_list and font_size > 15.0)
                        or (is_long and font_size > 14.0)
                        or (not is_title and font_size > 18.0)
                    ):
                        overflow_risk_count += 1; result["overflow_risk"] = True
                    else:
                        result["overflow_risk"] = False
                    result["large_font"] = font_size is not None and font_size > GLOBAL_MAX_FONT_PT
                    if plog: plog.event("render_text_element", "end", element_id=eid,
                                        duration_ms=round((time.perf_counter()-et0)*1000, 2),
                                        source_region_id=result.get("source_region_id"),
                                        font_size_pt=result.get("font_size_pt"),
                                        text_length=result.get("text_length"),
                                        line_count=result.get("line_count"),
                                        overflow_risk=result["overflow_risk"],
                                        large_font=result["large_font"],
                                        status=result["status"])

                elif kind == "image":
                    if plog: plog.event("render_image_element", "start", element_id=eid)
                    et0 = time.perf_counter()
                    result = self._render_image_element(s, element, slide_ir, manifest)
                    image_count += 1
                    if result.get("status") == "missing_asset_placeholder":
                        missing_asset += 1
                    if plog: plog.event("render_image_element", "end", element_id=eid,
                                        duration_ms=round((time.perf_counter()-et0)*1000, 2),
                                        source_region_id=result.get("source_region_id"),
                                        asset_exists=result.get("status") == "rendered",
                                        asset_path=result.get("asset_path"),
                                        status=result["status"])
                elif kind == "shape":
                    if plog: plog.event("render_shape_element", "start", element_id=eid)
                    et0 = time.perf_counter()
                    result = self._render_shape_element(s, element)
                    shape_count += 1
                    stype = result.get("shape_type", "?")
                    shape_type_histogram[stype] = shape_type_histogram.get(stype, 0) + 1
                    if result.get("status") == "unsupported_shape_type":
                        unsupported_shape_count += 1
                        failed_shape_count += 1
                    elif result.get("status") == "error":
                        failed_shape_count += 1
                    style_warning_count += result.get("style_warnings", 0)
                    if plog: plog.event("render_shape_element", "end", element_id=eid,
                                        duration_ms=round((time.perf_counter()-et0)*1000, 2),
                                        shape_type=stype, status=result["status"])
                else:
                    result = {"element_id": eid, "kind": kind, "status": "skipped_unknown_kind"}
                    self._add_warning("unknown_kind", f"{eid}: unknown kind {kind!r}")

                self._element_results.append(result)
                if result.get("status") not in ("rendered", "missing_asset_placeholder"):
                    failed += 1

            except Exception as exc:
                failed += 1
                self._element_results.append(
                    {"element_id": eid, "kind": kind, "status": "error", "error": str(exc)})
                self._add_warning("render_error", f"{eid}: {exc}")
                if plog: plog.error("render_element", f"{eid}: {exc}", exc=exc)

        if plog: plog.event("render_elements", "end",
                            input=len(elements), rendered=text_count+image_count+shape_count,
                            text=text_count, image=image_count, shape=shape_count,
                            failed=failed, missing_asset=missing_asset)

        logger.info("[render] slide: %.6f x %.6f", slide["width"], slide["height"])
        logger.info("[render] elements: %d", len(elements))

        # 6. Save PPTX
        if plog: plog.event("save_pptx", "start")
        t0 = time.perf_counter()
        cfg.output_path.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(cfg.output_path))
        if plog: plog.event("save_pptx", "end",
                            duration_ms=round((time.perf_counter()-t0)*1000, 2),
                            path=str(cfg.output_path))
        logger.info("[render] wrote: %s", cfg.output_path)

        # 7. Build & write report
        if plog: plog.event("write_render_report", "start")
        t0 = time.perf_counter()
        report = self._build_report(
            slide_ir, text_count, image_count, missing_asset, failed,
            font_sizes=font_sizes, large_font_count=large_font_count,
            overflow_risk_count=overflow_risk_count,
            shape_count=shape_count, failed_shape_count=failed_shape_count,
            unsupported_shape_count=unsupported_shape_count,
            style_warning_count=style_warning_count,
            shape_type_histogram=shape_type_histogram,
        )
        self._write_json(cfg.debug_dir / "06_render_report.json", report)
        self._write_json(cfg.debug_dir / "06_pptx_elements.json", self._element_results)
        if plog: plog.event("write_render_report", "end",
                            duration_ms=round((time.perf_counter()-t0)*1000, 2))

        return report

    # ------------------------------------------------------------------
    # Load / validate
    # ------------------------------------------------------------------

    def load_slide_ir(self) -> dict[str, Any]:
        if not self.config.slide_ir_path.exists():
            raise FileNotFoundError(f"SlideIR not found: {self.config.slide_ir_path}")
        return json.loads(self.config.slide_ir_path.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Presentation
    # ------------------------------------------------------------------

    def create_presentation(self, slide_info: dict[str, Any]) -> Presentation:
        w = float(slide_info["width"]); h = float(slide_info["height"])
        prs = Presentation()
        prs.slide_width = Inches(w); prs.slide_height = Inches(h)
        return prs

    def _render_background(self, slide, slide_ir: dict[str, Any]) -> None:
        if not self.config.render_background:
            return
        bg = slide_ir.get("background") or slide_ir.get("slide", {}).get("background")
        if not bg:
            return
        if bg.get("type") == "solid":
            c = bg.get("color", "#FFFFFF").lstrip("#")
            rgb = parse_hex_to_rgb(c)
            if rgb:
                try:
                    slide.background.fill.solid()
                    slide.background.fill.fore_color.rgb = RGBColor(*rgb)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Text element
    # ------------------------------------------------------------------

    def _render_text_element(self, slide, element: dict[str, Any]) -> tuple[dict[str, Any], float|None, dict[str, Any]|None]:
        bbox = element.get("bbox", {})
        left, top, width, height = bbox_to_emu(bbox)
        text = element.get("text") or ""
        metadata = element.get("metadata", {})
        source_type = metadata.get("source_type", "")
        region_type = metadata.get("region_type", "")
        style = element.get("style", {})

        font_face = style.get("font_face") or self.config.default_font_face
        font_size_pt, font_debug = estimate_font_size_pt(element)
        if style.get("font_size"):
            font_size_pt = min(float(style["font_size"]), font_size_pt)
        if self.config.default_font_size:
            font_size_pt = min(self.config.default_font_size, font_size_pt)
        font_size_emu = Pt(font_size_pt)

        txBox = slide.shapes.add_textbox(left, top, width, height)
        tf = txBox.text_frame; tf.clear(); tf.word_wrap = True
        try:
            tf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        except Exception:
            pass
        tf.margin_left   = inch_to_emu(DEFAULT_MARGIN_INCH)
        tf.margin_right  = inch_to_emu(DEFAULT_MARGIN_INCH)
        tf.margin_top    = inch_to_emu(MARGIN_TOP_INCH)
        tf.margin_bottom = inch_to_emu(MARGIN_BOTTOM_INCH)

        lines = text.split("\n") if text else [""]
        for i, line in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.text = line
            for run in p.runs:
                run.font.name = font_face; run.font.size = font_size_emu
                if source_type == "title" or region_type == "title":
                    run.font.bold = True

        result = {
            "element_id": element["id"], "source_region_id": element.get("source_region_id"),
            "kind": "text", "status": "rendered", "bbox": bbox, "ppt_shape_type": "textbox",
            "font_face": font_face, "font_size_pt": round(font_size_pt,1),
            "text_length": len(text), "line_count": max(1,len(lines)), "font_debug": font_debug,
        }
        return result, font_size_pt, font_debug

    # ------------------------------------------------------------------
    # Shape element  (Phase 5A-1)
    # ------------------------------------------------------------------

    SHAPE_TYPE_MAP: dict[str, int] = {
        "rect":      1,   # MSO_SHAPE.RECTANGLE
        "roundRect": 5,   # MSO_SHAPE.ROUNDED_RECTANGLE
        "ellipse":   9,   # MSO_SHAPE.OVAL
    }

    def _render_shape_element(self, slide, element: dict[str, Any]) -> dict[str, Any]:
        stype = element.get("shape_type", "?")
        bbox = element.get("bbox", {})
        style = element.get("style", {})
        style_warnings = 0

        if stype not in self.SHAPE_TYPE_MAP and stype != "line":
            return {"element_id": element["id"], "kind": "shape",
                    "shape_type": stype, "status": "unsupported_shape_type",
                    "style_warnings": 0}

        left, top, width, height = bbox_to_emu(bbox) if bbox else (0, 0, 0, 0)

        try:
            is_line = (stype == "line")
            if is_line:
                shape = self._render_line_shape(slide, element)
            else:
                mso_id = self.SHAPE_TYPE_MAP[stype]
                shape = slide.shapes.add_shape(mso_id, left, top, width, height)

            # ---- Fill (skip for line connectors) ----
            fill_color = style.get("fill")
            if not is_line:
                if fill_color:
                    rgb = parse_hex_to_rgb(str(fill_color))
                    if rgb:
                        try:
                            shape.fill.solid()
                            shape.fill.fore_color.rgb = RGBColor(*rgb)
                        except Exception:
                            style_warnings += 1
                    else:
                        style_warnings += 1
                else:
                    shape.fill.background()

            # ---- Line / stroke ----
            line_color = style.get("line")
            if not is_line:
                if line_color:
                    rgb = parse_hex_to_rgb(str(line_color))
                    if rgb:
                        try:
                            shape.line.color.rgb = RGBColor(*rgb)
                            shape.line.width = Pt(float(style.get("line_width", 1.0)))
                        except Exception:
                            style_warnings += 1
                    else:
                        style_warnings += 1
                elif shape.shape_type != 9:  # oval
                    shape.line.fill.background()

            # ---- Dash (skip for line connectors) ----
            if style.get("dash") and not is_line:
                try:
                    shape.line.dash_style = 2  # dash
                except Exception:
                    style_warnings += 1

            result: dict[str, Any] = {
                "element_id": element["id"],
                "kind": "shape",
                "shape_type": stype,
                "status": "rendered",
                "style": style,
                "style_warnings": style_warnings,
            }
            if is_line:
                result["start"] = element.get("start")
                result["end"] = element.get("end")
            else:
                result["bbox"] = bbox if bbox else None

            return result
        except Exception as exc:
            return {"element_id": element["id"], "kind": "shape",
                    "shape_type": stype, "status": "error",
                    "error": str(exc), "style_warnings": style_warnings}

    def _render_line_shape(self, slide, element: dict[str, Any]) -> Any:
        """Render a line connector between start and end points."""
        start = element.get("start", {})
        end = element.get("end", {})
        style = element.get("style", {})

        sx = inch_to_emu(float(start.get("x", 0)))
        sy = inch_to_emu(float(start.get("y", 0)))
        ex = inch_to_emu(float(end.get("x", 0)))
        ey = inch_to_emu(float(end.get("y", 0)))

        connector = slide.shapes.add_connector(
            1,  # MSO_CONNECTOR.STRAIGHT
            sx, sy, ex, ey,
        )

        line_color = style.get("line")
        if line_color:
            try:
                hex_str = str(line_color).lstrip("#")
                r, g, b = int(hex_str[0:2],16), int(hex_str[2:4],16), int(hex_str[4:6],16)
                connector.line.color.rgb = RGBColor(r, g, b)
            except Exception:
                pass

        lw = float(style.get("line_width", 1.0))
        connector.line.width = Pt(lw)

        if style.get("dash"):
            try:
                connector.line.dash_style = 2  # dash
            except Exception:
                pass

        return connector

    # ------------------------------------------------------------------
    # Image element
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Image element (v8.3: contain fit + aspect audit)
    # ------------------------------------------------------------------

    def _render_image_element(self, slide, element: dict[str, Any],
                              slide_ir: dict[str, Any], manifest: dict[str, Any]|None) -> dict[str, Any]:
        bbox = element.get("bbox", {})
        slot_left = float(bbox.get("x", 0))
        slot_top = float(bbox.get("y", 0))
        slot_w = float(bbox.get("w", 0))
        slot_h = float(bbox.get("h", 0))
        left, top, width, height = bbox_to_emu(bbox)
        asset_path = self._resolve_asset_path(element, slide_ir, manifest)

        fit_mode = self.config.image_fit_mode

        if asset_path and asset_path.exists():
            # Read asset dimensions for aspect audit
            asset_w_px, asset_h_px = 1, 1
            try:
                from PIL import Image as _PILImg
                with _PILImg.open(asset_path) as _asset_img:
                    asset_w_px, asset_h_px = _asset_img.size
            except Exception:
                pass

            # Compute actual render bbox based on fit mode
            render_left, render_top, render_w, render_h = left, top, width, height
            if fit_mode == "contain" and asset_w_px > 0 and asset_h_px > 0:
                render_left, render_top, render_w, render_h = _fit_image_contain(
                    slot_x=left, slot_y=top, slot_w=width, slot_h=height,
                    image_w_px=asset_w_px, image_h_px=asset_h_px,
                )

            slide.shapes.add_picture(str(asset_path), render_left, render_top, render_w, render_h)

            # Aspect audit
            slot_ar = slot_w / slot_h if slot_h > 0 else 1.0
            asset_ar = asset_w_px / asset_h_px if asset_h_px > 0 else 1.0
            render_w_in = render_w / 914400.0
            render_h_in = render_h / 914400.0
            rendered_ar = render_w_in / render_h_in if render_h_in > 0 else 1.0
            aspect_error_pct = abs(rendered_ar - asset_ar) / asset_ar * 100.0 if asset_ar > 0 else 0.0
            aspect_preserved = aspect_error_pct < 0.5

            return {
                "element_id": element["id"], "source_region_id": element.get("source_region_id"),
                "kind": "image", "status": "rendered", "bbox": bbox,
                "ppt_shape_type": "picture", "asset_path": str(asset_path),
                "image_fit_mode": fit_mode,
                "slot_bbox": {"x": round(slot_left, 6), "y": round(slot_top, 6),
                              "w": round(slot_w, 6), "h": round(slot_h, 6)},
                "rendered_bbox": {"x": round(render_left / 914400.0, 6),
                                  "y": round(render_top / 914400.0, 6),
                                  "w": round(render_w_in, 6), "h": round(render_h_in, 6)},
                "asset_size": [asset_w_px, asset_h_px],
                "asset_aspect_ratio": round(asset_ar, 4),
                "slot_aspect_ratio": round(slot_ar, 4),
                "rendered_aspect_ratio": round(rendered_ar, 4),
                "aspect_error_pct": round(aspect_error_pct, 2),
                "aspect_preserved": aspect_preserved,
            }

        self._add_warning("missing_asset", f"{element['id']}: asset not found")
        shape = slide.shapes.add_shape(1, left, top, width, height)
        shape.fill.solid(); shape.fill.fore_color.rgb = RGBColor(255,200,200)
        shape.text_frame.text = "MISSING IMAGE"
        for run in shape.text_frame.paragraphs[0].runs:
            run.font.size = Pt(10)
        return {"element_id": element["id"], "source_region_id": element.get("source_region_id"),
                "kind": "image", "status": "missing_asset_placeholder", "bbox": bbox,
                "ppt_shape_type": "placeholder_rectangle",
                "image_fit_mode": fit_mode,
                "slot_bbox": {"x": round(slot_left, 6), "y": round(slot_top, 6),
                              "w": round(slot_w, 6), "h": round(slot_h, 6)}}

    # ------------------------------------------------------------------
    # Asset path resolution
    # ------------------------------------------------------------------

    def _resolve_asset_path(self, element: dict[str, Any],
                            slide_ir: dict[str, Any], manifest: dict[str, Any]|None) -> Path|None:
        candidates: list[Path] = []
        abs_p = element.get("asset_abs_path")
        if abs_p: candidates.append(Path(abs_p))
        asset_rel = element.get("asset_path")
        if asset_rel and self._manifest_dir: candidates.append(self._manifest_dir/asset_rel)
        if asset_rel: candidates.append(self.config.slide_ir_path.parent/asset_rel)
        if asset_rel: candidates.append(Path.cwd()/asset_rel)
        for cand in candidates:
            if cand.exists(): return cand
        return None

    # ------------------------------------------------------------------
    # Report
    # ------------------------------------------------------------------

    def _build_report(self, slide_ir: dict[str, Any],
                      text_count: int, image_count: int,
                      missing_asset: int, failed: int,
                      font_sizes: list[float]|None=None,
                      large_font_count: int=0,
                      overflow_risk_count: int=0,
                      shape_count: int=0, failed_shape_count: int=0,
                      unsupported_shape_count: int=0,
                      style_warning_count: int=0,
                      shape_type_histogram: dict[str,int]|None=None) -> dict[str, Any]:
        slide = slide_ir["slide"]
        elements = slide_ir.get("elements", [])
        cfg = self.config
        font_sizes = font_sizes or []
        ok = (failed == 0 and len(self._validation_errors) == 0)

        if font_sizes:
            fmin, fmax, favg = min(font_sizes), max(font_sizes), sum(font_sizes)/len(font_sizes)
        else:
            fmin = fmax = favg = 0

        # v8.3: image aspect audit
        image_aspect_audit = _build_image_aspect_audit(self._element_results)

        return {
            "ok": ok, "slide_ir_path": str(cfg.slide_ir_path),
            "output_pptx": str(cfg.output_path),
            "slide": {"width": slide["width"], "height": slide["height"],
                       "aspect_ratio": slide.get("aspect_ratio","16:9")},
            "input_element_count": len(elements),
            "rendered_element_count": text_count+image_count+shape_count,
            "text_element_count": text_count, "image_element_count": image_count,
            "shape_element_count": shape_count,
            "rendered_shape_count": shape_count - failed_shape_count,
            "failed_shape_count": failed_shape_count,
            "unsupported_shape_type_count": unsupported_shape_count,
            "style_warning_count": style_warning_count,
            "shape_type_histogram": shape_type_histogram or {},
            "missing_asset_count": missing_asset, "failed_element_count": failed,
            "validation_error_count": len(self._validation_errors),
            "text_overflow_risk_count": overflow_risk_count,
            "large_font_count": large_font_count,
            "max_font_size_pt": round(fmax,1) if font_sizes else None,
            "font_size_stats": {"min": round(fmin,1), "max": round(fmax,1), "avg": round(favg,1)} if font_sizes else None,
            "warnings": list(self._warnings), "elements": self._element_results,
            "image_aspect_audit": image_aspect_audit,
            "outputs": {"pptx": str(cfg.output_path),
                         "pptx_elements": str(cfg.debug_dir/"06_pptx_elements.json"),
                         "render_report": str(cfg.debug_dir/"06_render_report.json")},
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _add_warning(self, wtype: str, message: str) -> None:
        self._warnings.append({"type": wtype, "message": message})
        logger.warning("[render] %s: %s", wtype, message)

    def _write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def _fit_image_contain(slot_x: int, slot_y: int, slot_w: int, slot_h: int,
                       image_w_px: int, image_h_px: int) -> tuple[int, int, int, int]:
    """Compute EMU coordinates that fit an image into a slot, preserving aspect ratio.

    v8.3: image content is centered in the slot, scaled to fit without stretching.
    """
    slot_ar = slot_w / slot_h if slot_h > 0 else 1.0
    image_ar = image_w_px / image_h_px if image_h_px > 0 else 1.0

    if image_ar > slot_ar:
        # Image wider than slot → fill slot width, letterbox vertically
        render_w = slot_w
        render_h = int(slot_w / image_ar)
    else:
        # Image taller than slot → fill slot height, letterbox horizontally
        render_h = slot_h
        render_w = int(slot_h * image_ar)

    render_x = slot_x + (slot_w - render_w) // 2
    render_y = slot_y + (slot_h - render_h) // 2

    return render_x, render_y, max(1, render_w), max(1, render_h)


def _build_image_aspect_audit(elements: list[dict[str, Any]]) -> dict[str, Any]:
    """v8.3: Build image aspect audit from element results."""
    images = [e for e in elements if e.get("kind") == "image" and e.get("status") == "rendered"]
    if not images:
        return {"image_count": 0, "image_fit_mode": None}

    errors = [img.get("aspect_error_pct", 0) for img in images]
    distorted = sum(1 for img in images if img.get("aspect_error_pct", 0) > 3.0)
    fit_mode = images[0].get("image_fit_mode", "?")

    return {
        "image_count": len(images),
        "image_fit_mode": fit_mode,
        "max_aspect_error_pct": round(max(errors), 2) if errors else None,
        "mean_aspect_error_pct": round(sum(errors) / len(errors), 2) if errors else None,
        "distorted_image_count": distorted,
    }
