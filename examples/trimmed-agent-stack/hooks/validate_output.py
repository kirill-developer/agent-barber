#!/usr/bin/env python3
"""Deterministic post-output validator (TRIZ Task 2 reassignment).

Replaces prose formatting/JSON/naming rules removed from AGENTS.md so the
supersystem (Python code) enforces them with zero prompt tokens and 100% accuracy.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Any, Dict, List

_SNAKE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def validate_report_payload(raw_json: str) -> List[str]:
    """Validate JSON syntax, absence of trailing commas, and snake_case keys."""
    errors: List[str] = []
    if re.search(r",\s*[}\]]", raw_json):
        errors.append("Trailing comma detected in JSON payload.")
    try:
        data: Any = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        errors.append(f"Invalid JSON: {exc}")
        return errors
    if not isinstance(data, dict):
        errors.append("Top-level payload must be a JSON object.")
        return errors

    def _check_keys(obj: Dict[str, Any], path: str = "$") -> None:
        for k, v in obj.items():
            if not _SNAKE_RE.match(k):
                errors.append(f"Key '{path}.{k}' is not snake_case.")
            if isinstance(v, dict):
                _check_keys(v, f"{path}.{k}")

    _check_keys(data)
    return errors


def _self_test() -> int:
    valid = '{"status": "ok", "tokens_saved": 4200, "meta": {"cache_safe": true}}'
    invalid = '{"BadKey": 1, "trailing": 2,}'
    assert validate_report_payload(valid) == [], f"Unexpected errors: {validate_report_payload(valid)}"
    errs = validate_report_payload(invalid)
    assert len(errs) >= 2, f"Expected errors for invalid JSON, got: {errs}"
    print("validate_output.py self-test passed (2/2 checks).")
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        return _self_test()
    raw = sys.stdin.read()
    errs = validate_report_payload(raw)
    if errs:
        for err in errs:
            print(err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
