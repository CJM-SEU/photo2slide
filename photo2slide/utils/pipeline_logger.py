"""Lightweight JSONL pipeline logger — no external dependencies.

Writes structured event logs in JSONL format to a file in the phase's
output directory.  Suitable for debugging, regression testing, and
end-to-end traceability.

Sensitive fields (token, Authorization, api_key) are redacted before write.
"""

from __future__ import annotations

import json
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any

# Fields whose values should never appear in logs
SENSITIVE_FIELDS = {
    "authorization", "token", "api_key", "apikey",
    "bearer", "secret", "password", "passwd",
    "MINERU_TOKEN", "MINERU_API_KEY",
}

# Values we never log (case-insensitive contains match)
SENSITIVE_VALUE_PATTERNS = ["bearer", "eyj"]


def _redact(data: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of *data* with sensitive values replaced by ``"***"``."""
    if not isinstance(data, dict):
        return data
    safe: dict[str, Any] = {}
    for key, value in data.items():
        if key.lower() in SENSITIVE_FIELDS:
            safe[key] = "***"
            continue
        if isinstance(value, str):
            lower = value.lower()
            if any(pat in lower for pat in SENSITIVE_VALUE_PATTERNS):
                safe[key] = "***"
                continue
        safe[key] = value
    return safe


# ---------------------------------------------------------------------------
# PipelineLogger
# ---------------------------------------------------------------------------


class PipelineLogger:
    """Writes structured JSONL events to ``log_path``.

    Usage::

        plog = PipelineLogger("phase3", Path("outputs/debug/phase3_pipeline.jsonl"))
        plog.event("load_slide_ir", "start")
        ...
        plog.event("load_slide_ir", "end", duration_ms=2.3, element_count=11)
        plog.warning("render_back", "soffice not found")
        plog.error("render_text", "shape creation failed", exc=RuntimeError("..."))
    """

    def __init__(
        self,
        phase: str,
        log_path: Path,
        run_id: str | None = None,
        verbose: bool = False,
    ) -> None:
        self.phase = phase
        self.log_path = Path(log_path)
        self.run_id = run_id
        self.verbose = verbose
        # Truncate on construction so each run starts fresh
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.write_text("")

    # -- helpers -----------------------------------------------------------

    def _write(self, entry: dict[str, Any]) -> None:
        entry.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S.") + f"{time.time():.3f}"[-3:])
        entry.setdefault("phase", self.phase)
        if self.run_id:
            entry.setdefault("run_id", self.run_id)
        entry = _redact(entry)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")
        if self.verbose:
            msg = entry.get("message") or f"{entry.get('step')}/{entry.get('event')}"
            print(f"[{entry.get('phase','?')}] {msg}", flush=True)

    # -- public API ---------------------------------------------------------

    def event(
        self,
        step: str,
        event: str,
        level: str = "info",
        message: str | None = None,
        **fields: Any,
    ) -> None:
        entry: dict[str, Any] = {
            "step": step,
            "event": event,
            "level": level,
            **fields,
        }
        if message:
            entry["message"] = message
        self._write(entry)

    def warning(self, step: str, message: str, **fields: Any) -> None:
        self.event(step, "warning", level="warning", message=message, **fields)

    def error(
        self,
        step: str,
        message: str,
        exc: Exception | None = None,
        **fields: Any,
    ) -> None:
        extra: dict[str, Any] = {}
        if exc is not None:
            extra["error_type"] = type(exc).__name__
            extra["error"] = str(exc)
            extra["traceback"] = traceback.format_exc()
        self.event(step, "error", level="error", message=message, **extra, **fields)

    @contextmanager
    def timer(self, step: str, **fields: Any):
        """Context manager that logs ``start`` and ``end`` with duration_ms."""
        t0 = time.perf_counter()
        self.event(step, "start", **fields)
        try:
            yield
            duration_ms = (time.perf_counter() - t0) * 1000.0
            self.event(step, "end", duration_ms=round(duration_ms, 2), **fields)
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            self.event(step, "error", duration_ms=round(duration_ms, 2),
                       level="error", message=str(exc),
                       error_type=type(exc).__name__,
                       traceback=traceback.format_exc(),
                       **fields)
            raise
