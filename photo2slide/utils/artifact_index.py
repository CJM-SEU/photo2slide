"""Artifact index — lists all key pipeline outputs with relative + abs paths."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_artifact_index(
    run_id: str,
    out_root: Path,
    debug_dir: Path,
) -> list[dict[str, Any]]:
    """Scan standard output locations and return an artifact list.

    Each entry has ``path`` (relative to *out_root*) and ``abs_path``.
    """
    artifacts: list[dict[str, Any]] = [
        {"name": "manifest",         "phase": "phase0", "abs_path": str(out_root / "mineru" / run_id / "manifest.json")},
        {"name": "layout_json",      "phase": "phase0", "abs_path": str(out_root / "mineru" / run_id / "extracted" / "layout.json")},
        {"name": "raw_regions",      "phase": "phase1", "abs_path": str(debug_dir / "01_raw_regions.json")},
        {"name": "phase1_stats",     "phase": "phase1", "abs_path": str(debug_dir / "01_adapter_stats.json")},
        {"name": "phase2_report",    "phase": "phase2", "abs_path": str(debug_dir / "05_phase2_report.json")},
        {"name": "slide_ir",         "phase": "phase2", "abs_path": str(debug_dir / "05_slide_ir.json")},
        {"name": "pptx",             "phase": "phase3", "abs_path": str(out_root / f"{run_id}_v1.pptx")},
        {"name": "render_report",    "phase": "phase3", "abs_path": str(debug_dir / "06_render_report.json")},
        {"name": "pptx_elements",    "phase": "phase3", "abs_path": str(debug_dir / "06_pptx_elements.json")},
        {"name": "rendered_png",     "phase": "phase3", "abs_path": str(debug_dir / "06_rendered_pptx.png")},
        {"name": "render_overlay",   "phase": "phase3", "abs_path": str(debug_dir / "06_render_overlay.png")},
        {"name": "pipeline_report",  "phase": "phase4", "abs_path": str(debug_dir / "07_pipeline_report.json")},
        {"name": "eval_report",      "phase": "phase4", "abs_path": str(debug_dir / "07_eval_report.json")},
        {"name": "side_by_side",     "phase": "phase4", "abs_path": str(debug_dir / "07_side_by_side.png")},
        {"name": "visual_diff",      "phase": "phase4", "abs_path": str(debug_dir / "07_visual_diff.png")},
    ]

    import os
    out_str = str(out_root)
    for a in artifacts:
        p = Path(a["abs_path"])
        a["path"] = os.path.relpath(a["abs_path"], out_str) if p.is_absolute() else a["abs_path"]
        a["exists"] = p.exists()
        a["size_bytes"] = p.stat().st_size if p.exists() else None

    return artifacts


def write_artifact_index(run_id: str, out_root: Path, debug_dir: Path) -> Path:
    index = build_artifact_index(run_id, out_root, debug_dir)
    out_path = debug_dir / "07_artifact_index.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"run_id": run_id, "artifacts": index}, indent=2, ensure_ascii=False))
    return out_path
