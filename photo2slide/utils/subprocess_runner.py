"""Stable subprocess runner for executing Phase CLI commands.

Provides ``CommandResult`` and ``run_command()`` for safe, logged
subprocess execution.  Never logs tokens or API keys.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class CommandResult:
    ok: bool
    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "command": " ".join(self.command),
            "returncode": self.returncode,
            "stdout": self.stdout[-2000:],
            "stderr": self.stderr[-2000:],
            "duration_ms": round(self.duration_ms, 2),
            "error": self.error,
        }


def run_command(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> CommandResult:
    """Execute *command* and return a structured result.

    The environment inherits from ``os.environ``; *env* entries are added
    on top.  Sensitive variables are not logged.
    """
    import os as _os

    merged_env = dict(_os.environ)
    if env:
        merged_env.update(env)

    # Redact sensitive vars from any error/log context
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            env=merged_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        duration_ms = (time.perf_counter() - t0) * 1000.0
        ok = proc.returncode == 0
        return CommandResult(
            ok=ok,
            command=command,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            duration_ms=duration_ms,
            error=None if ok else f"exit code {proc.returncode}",
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        return CommandResult(
            ok=False,
            command=command,
            returncode=-1,
            stdout="",
            stderr=str(exc),
            duration_ms=duration_ms,
            error=f"timeout after {timeout}s",
        )
    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        return CommandResult(
            ok=False,
            command=command,
            returncode=-1,
            stdout="",
            stderr=str(exc),
            duration_ms=duration_ms,
            error=str(exc),
        )
