"""Phase 5A-2V: VLM visual primitive proposer (orchestrator).

Orchestrates: VLM client → raw proposal → validator → VisualPrimitiveIR.
Supports ``backend=mock`` (local) and ``backend=vlm`` (Kimi API).

Raw proposal dict passes through ``_vlm_raw_text``, ``_vlm_response``,
``_vlm_duration_ms`` so CLI can save them as artifacts.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from photo2slide.phase5.vlm_visual_primitive_validator import (
    validate_and_convert_vlm_proposal_to_visual_ir,
)
from photo2slide.phase5.vlm_visual_primitive_gate import apply_vlm_primitive_gates
from photo2slide.phase5.vlm_client import propose_via_backend

logger = logging.getLogger(__name__)


def propose_and_validate(
    input_image_path: str | Path,
    *,
    slide_ir: dict[str, Any] | None = None,
    backend: str = "mock",
    prompt: str | None = None,
    min_confidence: float = 0.5,
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run VLM proposal + validation + gating pipeline.

    Returns ``(raw_proposal_with_meta, visual_primitives_ir, combined_report)``.
    """
    # Step 1: VLM proposal
    raw = propose_via_backend(
        str(input_image_path), backend=backend, prompt=prompt, config=config,
    )

    # Extract metadata (keep copies — Fix 6: don't lose _vlm_response)
    vlm_error = raw.pop("_vlm_error", False) if isinstance(raw, dict) else True
    vlm_error_result = dict(raw.pop("_vlm_error_result", {}))
    parse_error = raw.pop("_parse_error", False)
    parse_report = dict(raw.pop("_parse_report", {}))
    vlm_response = dict(raw.pop("_vlm_response", {}))
    vlm_duration_ms = raw.pop("_vlm_duration_ms", 0)

    # Step 2: Validate + convert
    if vlm_error and len(raw.get("primitives", [])) == 0:
        from photo2slide.phase5.vlm_visual_primitive_validator import _empty_ir
        vp_ir = _empty_ir()
        vp_report = {
            "ok": False, "backend": backend,
            "raw_primitive_count": 0, "kept_primitive_count": 0,
            "dropped_primitive_count": 0,
            "api_call_ok": False, "parse_ok": False,
            "warnings": [{"type": "vlm_error", "error": vlm_error_result.get("error", "unknown")}],
        }
    else:
        vp_ir, vp_report = validate_and_convert_vlm_proposal_to_visual_ir(
            raw, slide_ir=slide_ir, min_confidence=min_confidence,
        )
        vp_report["api_call_ok"] = not vlm_error
        vp_report["parse_ok"] = not parse_error

    # Step 3: Asset-aware + overlap gates
    gate_report: dict[str, Any] = {}
    if vp_ir.get("primitives"):
        filtered, gate_report = apply_vlm_primitive_gates(
            vp_ir["primitives"], slide_ir=slide_ir,
        )
        vp_ir["primitives"] = filtered

    # Step 4: Combined report (Fix 7: gate-recomputed counts)
    gate_drop = gate_report.get("gate_drop_count", 0)
    final_kept = gate_report.get("final_kept_count", vp_report.get("kept_primitive_count", 0))

    report = {
        "ok": (not vlm_error and not parse_error),
        "backend": backend,
        "api_call_ok": not vlm_error,
        "parse_ok": not parse_error,
        "validator_ok": vp_report.get("ok", True),
        "raw_primitive_count": vp_report.get("raw_primitive_count", 0),
        "kept_primitive_count": final_kept,
        "dropped_primitive_count": vp_report.get("dropped_primitive_count", 0) + gate_drop,
        "validator_drop_count": vp_report.get("dropped_primitive_count", 0),
        "gate_drop_count": gate_drop,
        "low_confidence_drop_count": vp_report.get("low_confidence_drop_count", 0),
        "unsupported_primitive_count": vp_report.get("unsupported_primitive_count", 0),
        "bbox_out_of_bounds_count": vp_report.get("bbox_out_of_bounds_count", 0),
        "semantic_redraw_blocked_count": vp_report.get("semantic_redraw_blocked_count", 0),
        "forbidden_region_drop_count": vp_report.get("forbidden_region_drop_count", 0),
        "asset_overlap_drop_count": gate_report.get("asset_overlap_drop_count", 0),
        "role_normalized_count": vp_report.get("role_normalized_count", 0),
        "style_warning_count": vp_report.get("style_warning_count", 0),
        "z_order_adjust_count": gate_report.get("z_order_adjust_count", 0),
        "fill_removed_count": gate_report.get("fill_removed_count", 0),
        "text_overlap_adjust_count": gate_report.get("text_overlap_adjust_count", 0),
        "shape_type_histogram": gate_report.get("final_shape_type_histogram",
                                                 vp_report.get("shape_type_histogram", {})),
        "role_histogram": gate_report.get("final_role_histogram",
                                           vp_report.get("role_histogram", {})),
        "warnings": vp_report.get("warnings", []),
        "vlm_error": vlm_error_result.get("error") if vlm_error else None,
        "vlm_error_type": vlm_error_result.get("error_type") if vlm_error else None,
        "vlm_duration_ms": vlm_duration_ms,
        "parse_error": parse_report.get("error") if parse_error else None,
    }

    # Attach metadata to raw for artifact saving (Fix 3: preserve success-path values)
    if not raw.get("_vlm_raw_text"):
        raw["_vlm_raw_text"] = vlm_error_result.get("raw_text", "")
    raw.setdefault("_vlm_duration_ms", vlm_duration_ms)
    raw.setdefault("_vlm_response", vlm_response)
    if vlm_error_result:
        raw["_vlm_error_result"] = vlm_error_result

    return raw, vp_ir, report
