"""Phase 2.5 CLI: Run LayoutIR Repair Agent.

Usage:
    python -m photo2slide.cli.run_layout_repair_agent \
        --input-image Raw_photos/13.jpeg \
        --slide-ir outputs_batch_v5/13/debug/05_slide_ir.json \
        --output-dir outputs_batch_v5/13/debug_layout_repair \
        --provider mock --max-iter 3 --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=False)
except ImportError:
    pass

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 2.5: LayoutIR Repair Agent")
    p.add_argument("--input-image", required=True, type=str)
    p.add_argument("--slide-ir", required=True, type=str)
    p.add_argument("--output-dir", required=True, type=str)
    p.add_argument("--provider", default="mock", type=str)
    p.add_argument("--model", default="kimi-k2.5", type=str)
    p.add_argument("--max-iter", default=3, type=int)
    p.add_argument("--image-fit-mode", default="contain", type=str)
    p.add_argument("--render-back", default="true", type=str)
    p.add_argument("--verbose", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stderr)

    from photo2slide.phase25.layout_repair_agent import run_layout_repair

    summary = run_layout_repair(
        target_image=args.input_image,
        slide_ir_path=args.slide_ir,
        output_dir=args.output_dir,
        provider=args.provider,
        model=args.model,
        max_iter=args.max_iter,
        backend=args.provider if args.provider == "mock" else "vlm",
        image_fit_mode=args.image_fit_mode,
        run_id=Path(args.slide_ir).stem,
    )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary.get("layout_repair_ok") else 1


if __name__ == "__main__":
    sys.exit(main())
