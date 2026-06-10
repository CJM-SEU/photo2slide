"""Tests for PipelineLogger."""

import json
from pathlib import Path

import pytest

from photo2slide.utils.pipeline_logger import PipelineLogger


def test_pipeline_logger_writes_jsonl(tmp_path: Path):
    """Basic start/end/error events are written as valid JSONL."""
    log_path = tmp_path / "test.jsonl"
    plog = PipelineLogger("test", log_path)

    plog.event("step_a", "start", count=5)
    plog.event("step_a", "end", duration_ms=12.3, count=5)
    plog.warning("step_b", "something fishy", detail="x")
    plog.error("step_c", "it broke", exc=ValueError("bad value"))

    assert log_path.exists()
    lines = log_path.read_text().strip().split("\n")
    assert len(lines) == 4

    for line in lines:
        entry = json.loads(line)
        assert "ts" in entry
        assert "phase" in entry
        assert entry["phase"] == "test"
        assert "step" in entry
        assert "event" in entry
        assert "level" in entry

    # Verify specific entries
    entries = [json.loads(line) for line in lines]
    assert entries[0]["event"] == "start"
    assert entries[3]["event"] == "error"
    assert entries[3]["error_type"] == "ValueError"


def test_pipeline_logger_redacts_sensitive_fields(tmp_path: Path):
    """Authorization, token, api_key fields are redacted."""
    log_path = tmp_path / "sensitive.jsonl"
    plog = PipelineLogger("test", log_path)

    plog.event("step", "start", Authorization="Bearer secret123")
    plog.event("step", "end", MINERU_TOKEN="eyJabc...", api_key="sk-123")

    lines = log_path.read_text().strip().split("\n")
    entry0 = json.loads(lines[0])
    entry1 = json.loads(lines[1])

    assert entry0["Authorization"] == "***"
    assert entry1["MINERU_TOKEN"] == "***"
    assert entry1["api_key"] == "***"


def test_pipeline_logger_redacts_bearer_value(tmp_path: Path):
    """Values containing 'bearer' or 'eyJ' are redacted regardless of key."""
    log_path = tmp_path / "bearer.jsonl"
    plog = PipelineLogger("test", log_path)

    plog.event("step", "start", header="Bearer abc.def.ghi")
    plog.event("step", "end", jwt="eyJhbGciOiJIUzI1NiJ9.xxx")

    lines = log_path.read_text().strip().split("\n")
    entry0 = json.loads(lines[0])
    entry1 = json.loads(lines[1])

    assert entry0["header"] == "***"
    assert entry1["jwt"] == "***"


def test_pipeline_logger_timer_context(tmp_path: Path):
    """Timer context manager logs start and end with duration."""
    log_path = tmp_path / "timer.jsonl"
    plog = PipelineLogger("test", log_path)

    with plog.timer("load_data", file="data.json"):
        pass  # quick operation

    lines = log_path.read_text().strip().split("\n")
    assert len(lines) == 2
    e0, e1 = json.loads(lines[0]), json.loads(lines[1])
    assert e0["event"] == "start"
    assert e1["event"] == "end"
    assert "duration_ms" in e1
    assert e1["duration_ms"] >= 0


def test_pipeline_logger_timer_exception(tmp_path: Path):
    """Timer context logs error with traceback when an exception occurs."""
    log_path = tmp_path / "timer_err.jsonl"
    plog = PipelineLogger("test", log_path)

    try:
        with plog.timer("failing_step"):
            raise RuntimeError("boom")
    except RuntimeError:
        pass

    lines = log_path.read_text().strip().split("\n")
    entries = [json.loads(line) for line in lines]
    assert entries[0]["event"] == "start"
    error_entry = [e for e in entries if e["event"] == "error"]
    assert len(error_entry) == 1
    assert "traceback" in error_entry[0]
    assert "RuntimeError" in error_entry[0].get("error_type", "")
