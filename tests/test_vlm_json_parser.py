"""Tests for Phase 5A-2V: VLM JSON parser."""

from photo2slide.phase5.vlm_json_parser import extract_json_object_from_text


def test_extract_pure_json():
    text = '{"schema_version":"v1","primitives":[]}'
    obj, report = extract_json_object_from_text(text)
    assert obj is not None
    assert obj["schema_version"] == "v1"
    assert report["ok"] is True
    assert report["source"] == "pure_json"


def test_extract_json_code_block():
    text = '```json\n{"schema_version":"v1","primitives":[]}\n```'
    obj, report = extract_json_object_from_text(text)
    assert obj is not None
    assert report["source"] == "json_code_block"


def test_extract_json_code_block_no_lang():
    text = '```\n{"schema_version":"v1","primitives":[]}\n```'
    obj, _ = extract_json_object_from_text(text)
    assert obj is not None


def test_extract_embedded_json():
    text = 'Here is the output: {"schema_version":"v1","primitives":[]} and that is all.'
    obj, report = extract_json_object_from_text(text)
    assert obj is not None
    assert report["source"] == "embedded_json"


def test_extract_invalid_json_fails():
    text = "This is not JSON at all."
    obj, report = extract_json_object_from_text(text)
    assert obj is None
    assert report["ok"] is False
    assert "parse_error_count" in report


def test_extract_prefers_first_valid_json():
    text = '{"a":1} garbage {"b":2}'
    obj, _ = extract_json_object_from_text(text)
    assert obj is not None
    assert obj == {"a": 1}


def test_extract_nested_braces():
    text = '{"outer": {"inner": [1,2,3]}, "x": 1} trailing'
    obj, _ = extract_json_object_from_text(text)
    assert obj is not None
    assert obj["outer"] == {"inner": [1, 2, 3]}


def test_extract_empty_input():
    obj, report = extract_json_object_from_text("")
    assert obj is None
    assert report["ok"] is False


def test_extract_code_block_with_text_before():
    text = 'Some explanation...\n```json\n{"key":"val"}\n```\nMore text.'
    obj, _ = extract_json_object_from_text(text)
    assert obj is not None
    assert obj["key"] == "val"
