"""Runs a calculation on stored selections and keeps the result, each number under its own ref."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from signal380 import dataset, methods, sources
from signal380.readings import load_readings

INSERT_RESULT = "INSERT OR REPLACE INTO result VALUES (?, ?, ?, ?, ?, ?)"
INSERT_NUMBER = "INSERT OR REPLACE INTO result_number VALUES (?, ?, ?)"
SELECTION = "SELECT body FROM selection WHERE data_id = ?"
NUMBER = "SELECT body FROM result_number WHERE ref = ?"


class StoredNumber(methods.Number):
    ref: str  # "res:<result_id>:<key>"


class Result(BaseModel):
    result_id: str
    method: str
    numbers: list[StoredNumber]
    notes: list[str]


Method = Callable[[list[methods.Series], dict[str, Any]], methods.Outcome]


def _one(found: list[methods.Series]) -> methods.Series:
    if len(found) != 1:
        raise ValueError("this method takes one data_id")
    return found[0]


METHODS: dict[str, Method] = {
    "summary": lambda found, options: methods.summary(_one(found), options.get("per", "all")),
    "total": lambda found, options: methods.total(_one(found)),
}


def _series(conn: sqlite3.Connection, data_id: str) -> tuple[methods.Series, dataset.Selection]:
    stored = conn.execute(SELECTION, (data_id,)).fetchone()
    if stored is None:
        raise sources.SourceError(f"unknown data_id: {data_id}; call get_data first")
    chosen = dataset.Selection.model_validate_json(stored["body"])
    name = " ".join([chosen.dataset_id, chosen.field, *chosen.filters.values()])
    found = methods.Series(
        name=name, unit=chosen.unit, step=chosen.step, rows=dataset.rows(conn, data_id),
        reading=load_readings().get((chosen.dataset_id, chosen.field)),
        missing=chosen.missing, doubtful=chosen.quality.get(methods.DOUBTFUL, 0),
    )  # fmt: skip
    return found, chosen


def analyse(
    conn: sqlite3.Connection, method: str, data_ids: list[str], options: dict[str, Any]
) -> Result:
    """One method on one or more selections. The same question gives the same refs."""
    if method not in METHODS:
        raise ValueError(f"unknown method: {method}; known: {', '.join(METHODS)}")
    loaded = [_series(conn, data_id) for data_id in data_ids]
    outcome = METHODS[method]([series for series, _ in loaded], options)
    asked = [method, options, data_ids, [chosen.fetched_at for _, chosen in loaded]]
    result_id = hashlib.sha256(json.dumps(asked, sort_keys=True, default=str).encode()).hexdigest()
    result_id = result_id[:8]
    numbers = [
        StoredNumber(**n.model_dump(), ref=f"res:{result_id}:{n.key}") for n in outcome.numbers
    ]
    notes = list(dict.fromkeys([note for _, c in loaded for note in c.notes] + outcome.notes))
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(INSERT_RESULT, (result_id, method, json.dumps(options, default=str),
                                 json.dumps(data_ids), json.dumps(notes), now))  # fmt: skip
    conn.executemany(INSERT_NUMBER, [(n.ref, result_id, n.model_dump_json()) for n in numbers])
    conn.commit()
    return Result(result_id=result_id, method=method, numbers=numbers, notes=notes)


def number(conn: sqlite3.Connection, ref: str) -> StoredNumber | None:
    stored = conn.execute(NUMBER, (ref,)).fetchone()
    return StoredNumber.model_validate_json(stored["body"]) if stored else None
