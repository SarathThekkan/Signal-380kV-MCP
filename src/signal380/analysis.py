"""Runs a calculation on stored selections and keeps the result, each number under its own ref."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from signal380 import compare, dataset, methods, sources
from signal380.readings import load_readings
from signal380.rules import BRUSSELS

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


class Options(BaseModel):
    """Every option any method takes; anything else is refused."""

    model_config = ConfigDict(extra="forbid")
    per: methods.Per = "all"
    capacity_mw: float | None = Field(default=None, gt=0)
    of: Literal["total", "summary", "share_of_total", "usage_rate"] | None = None
    start: datetime | None = None  # of an event; without a zone it is Brussels time
    end: datetime | None = None
    level: float | None = None
    basis: str | None = Field(default=None, max_length=100)
    below: float = Field(default=10.0, gt=0)
    count: int = Field(default=5, ge=1, le=20)


Method = Callable[[list[methods.Series], Options], methods.Outcome]


def _one(found: list[methods.Series]) -> methods.Series:
    if len(found) != 1:
        raise ValueError("this method takes one data_id")
    return found[0]


def _usage(found: list[methods.Series], options: Options) -> methods.Outcome:
    if options.capacity_mw is None:
        raise ValueError("usage_rate needs the option capacity_mw")
    if options.per not in ("all", "month"):
        raise ValueError("usage_rate is per 'all' or 'month'")
    basis = options.basis or f"{options.capacity_mw:g} MW, as given"
    return methods.usage_rate(_one(found), options.capacity_mw, basis, options.per)


def _compare_periods(found: list[methods.Series], options: Options) -> methods.Outcome:
    if len(found) != 2:
        raise ValueError("compare_periods takes two data_ids")
    of = options.of
    if of is None:
        summed = all(s.reading and s.reading.kind in methods.SUMMED for s in found)
        of = "total" if summed else "summary"
    earlier, later = sorted(
        (METHODS[of]([s], options) for s in found), key=lambda o: min(n.start for n in o.numbers)
    )
    difference = compare.compare_periods(earlier, later)
    sides = [
        n.model_copy(update={"key": f"{name}:{n.key}"})
        for name, side in (("earlier", earlier), ("later", later))
        for n in side.numbers
    ]
    notes = earlier.notes + later.notes + difference.notes
    return methods.Outcome(numbers=sides + difference.numbers, notes=notes)


def _event(found: list[methods.Series], options: Options) -> methods.Outcome:
    if options.start is None or options.end is None:
        raise ValueError("around_event needs the options start and end")
    start, end = (t if t.tzinfo else t.replace(tzinfo=BRUSSELS)
                  for t in (options.start, options.end))  # fmt: skip
    return compare.around_event(_one(found), start, end)


def _similar(found: list[methods.Series], options: Options) -> methods.Outcome:
    if options.level is None:
        raise ValueError("similar_events needs the option level")
    return compare.similar_events(_one(found), options.level)


METHODS: dict[str, Method] = {
    "summary": lambda found, options: methods.summary(_one(found), options.per),
    "total": lambda found, options: methods.total(_one(found)),
    "share_of_total": lambda found, options: methods.share_of_total(_one(found)),
    "usage_rate": _usage,
    "lowest_periods": lambda found, options: methods.lowest_periods(
        _one(found), options.below, options.count
    ),
    "compare_periods": _compare_periods,
    "around_event": _event,
    "similar_events": _similar,
    "compare_series": lambda found, options: compare.compare_series(found),
}


def _last_day(chosen: dataset.Selection) -> date:
    """The last Brussels day with a value, not later than the day asked for."""
    end, last = date.fromisoformat(chosen.end), chosen.last_value_at
    if not last:
        return end
    if len(last) <= 10:
        return min(end, methods.bucket_days(last)[1])
    return min(end, datetime.fromisoformat(last).astimezone(BRUSSELS).date())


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
        first=date.fromisoformat(chosen.start), last=_last_day(chosen),
    )  # fmt: skip
    return found, chosen


def analyse(
    conn: sqlite3.Connection, method: str, data_ids: list[str], options: dict[str, Any]
) -> Result:
    """One method on one or more selections. The same question gives the same refs."""
    if method not in METHODS:
        raise ValueError(f"unknown method: {method}; known: {', '.join(METHODS)}")
    checked = Options.model_validate(options)
    loaded = [_series(conn, data_id) for data_id in data_ids]
    outcome = METHODS[method]([series for series, _ in loaded], checked)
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
