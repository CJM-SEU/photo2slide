"""Phase 5A-2V: Extract JSON from raw VLM model output text.

Handles:
- Pure JSON output
- ````json ... ```` code blocks
- Text with embedded JSON objects
- Multiple blocks → picks the first valid one
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


def extract_json_object_from_text(text: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Extract the first valid JSON object from *text*.

    Returns ``(parsed_dict, report)``.  *parsed_dict* is None on failure.
    """
    if not text or not isinstance(text, str):
        return None, {"ok": False, "parse_error_count": 1,
                      "error": "empty or non-string input"}

    # Attempt 1: pure JSON
    result, source = _try_parse(text)
    if result is not None:
        return result, {"ok": True, "parse_error_count": 0, "source": source}

    # Attempt 2: ```json ... ``` code block
    blocks = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text)
    for block in blocks:
        result, _ = _try_parse(block.strip())
        if result is not None:
            return result, {"ok": True, "parse_error_count": 0,
                           "source": "json_code_block"}

    # Attempt 3: find JSON-like structure via brace matching
    start = text.find("{")
    while start != -1:
        end = _find_closing_brace(text, start)
        if end > start:
            candidate = text[start:end + 1]
            result, _ = _try_parse(candidate)
            if result is not None:
                return result, {"ok": True, "parse_error_count": 0,
                               "source": "embedded_json"}
            start = text.find("{", start + 1)
        else:
            break

    return None, {
        "ok": False, "parse_error_count": 1,
        "error": "no valid JSON object found in text",
        "text_preview": text[:200],
    }


def _try_parse(candidate: str) -> tuple[dict[str, Any] | None, str]:
    """Try to parse *candidate* as JSON.  Returns (parsed, "pure_json") or (None, "")."""
    try:
        obj = json.loads(candidate)
        if isinstance(obj, dict):
            return obj, "pure_json"
    except (json.JSONDecodeError, ValueError):
        pass
    return None, ""


def _find_closing_brace(text: str, start: int) -> int:
    """Find the matching closing brace for a JSON object starting at *start*."""
    if start >= len(text) or text[start] != "{":
        return -1
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1
