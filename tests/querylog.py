"""Recorded Elia query replies, found again by the request made (see record_fixtures.py)."""

import hashlib
import json


def name(path: str, params: dict[str, str | int] | None) -> str:
    text = json.dumps([path, params or {}], sort_keys=True)
    return "q_" + hashlib.sha256(text.encode()).hexdigest()[:16]
