"""Runs a calculation on stored selections and keeps the result, each number under its own ref."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from signal380 import catalogue, compare, dataset, influence, methods, sources
from signal380.readings import load_readings
from signal380.rules import BRUSSELS

INSERT_RESULT = "INSERT OR REPLACE INTO result VALUES (?, ?, ?, ?, ?, ?)"
INSERT_NUMBER = "INSERT OR REPLACE INTO result_number VALUES (?, ?, ?)"
SELECTION = "SELECT body FROM selection WHERE data_id = ?"
NUMBER = "SELECT body FROM result_number WHERE ref = ?"
COMPARING = ("around_event", "compare_periods")
ROWS = TypeAdapter(list[dict[str, Any]])
MAX_NUMBERS = 300  # about 20,000 tokens; assistants refuse results above 25,000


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
    influence_of: influence.Event | None = None
    basis: str | None = Field(default=None, max_length=100)
    below: float = Field(default=10.0, gt=0)
    count: int = Field(default=5, ge=1, le=20)

    _end = field_validator("end", mode="before")(influence.whole_day)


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
    a, b = found
    if (a.name, a.parts) != (b.name, b.parts):
        raise ValueError("compare_periods needs the same data, place and parts twice")
    if a.first and b.first and a.last and b.last and a.first <= b.last and b.first <= a.last:
        raise ValueError("the two periods overlap; give two separate periods")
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


def load_series(conn: sqlite3.Connection, data_id: str) -> tuple[methods.Series, dataset.Selection]:
    stored = conn.execute(SELECTION, (data_id,)).fetchone()
    if stored is None:
        raise sources.SourceError(f"unknown data_id: {data_id}; call get_data first")
    chosen = dataset.Selection.model_validate_json(stored["body"])
    parts = sorted(chosen.split_values or [])
    words = [chosen.dataset_id, chosen.field, *chosen.filters.values(), *parts]
    if chosen.dataset_id.startswith(catalogue.CORE):  # its field is only "value"
        words = [chosen.dataset_id.removeprefix(catalogue.CORE)]
    name = " ".join(words)
    found = methods.Series(
        name=name, parts=parts, unit=chosen.unit, step=chosen.step,
        rows=dataset.rows(conn, data_id),
        reading=load_readings().get((chosen.dataset_id, chosen.field)),
        missing=chosen.missing, doubtful=chosen.quality.get(methods.DOUBTFUL, 0),
        first=date.fromisoformat(chosen.start), last=_last_day(chosen),
    )  # fmt: skip
    return found, chosen


def messages_of_plants(
    conn: sqlite3.Connection | None, fetch: catalogue.Fetch
) -> list[dict[str, Any]]:
    """Every outage message, every version: a later one can cancel or move an outage."""
    return _outage_messages(conn, fetch)[0]


def _outage_messages(
    conn: sqlite3.Connection | None, fetch: catalogue.Fetch
) -> tuple[list[dict[str, Any]], str]:
    """The messages and when they were fetched."""
    found = catalogue.load(conn, "ods202") if conn else None
    source = found.source_id if found else "elia_od_catalogue"
    raw = fetch(source, {"limit": -1}, path="ods202/exports/json", conn=conn)
    if raw.status != 200:
        raise sources.FetchError(f"HTTP {raw.status}")
    try:
        return ROWS.validate_json(raw.body), raw.fetched_at
    except ValueError as exc:
        raise sources.FetchError("unexpected reply from ods202") from exc


def _checked(conn: sqlite3.Connection, method: str, loaded: list[methods.Series],
             event: influence.Event,
             fetch: catalogue.Fetch) -> tuple[methods.Outcome, str]:  # fmt: skip
    """The influence checks on all the selections together."""
    if method not in COMPARING:
        raise ValueError(f"influence_of works with {' and '.join(COMPARING)} only")
    if len({(s.name, s.step) for s in loaded}) > 1:
        raise ValueError("the checks need selections of the same data and step")
    rows = [row for s in loaded for row in s.rows]
    found, fetched_at = _outage_messages(conn, fetch)
    merged = loaded[0].model_copy(update={"rows": rows})
    return influence.checks(merged, event, found), fetched_at


def analyse(
    conn: sqlite3.Connection,
    method: str,
    data_ids: list[str],
    options: dict[str, Any],
    fetch: catalogue.Fetch = sources.fetch,
) -> Result:
    """One method on one or more selections. The same question gives the same refs."""
    if method not in METHODS:
        raise ValueError(f"unknown method: {method}; known: {', '.join(METHODS)}")
    checked = Options.model_validate(options)
    loaded = [load_series(conn, data_id) for data_id in data_ids]
    found = [series for series, _ in loaded]
    event = checked.influence_of
    if event and method == "around_event":
        checked = checked.model_copy(update={"start": event.start, "end": event.end})
    checks, extra = None, {}
    if event:
        checks, extra["outages_fetched_at"] = _checked(conn, method, found, event, fetch)
    outcome = METHODS[method](found, checked)
    if checks:
        outcome = methods.Outcome(numbers=outcome.numbers + checks.numbers,
                                  notes=outcome.notes + checks.notes)  # fmt: skip
    if len(outcome.numbers) > MAX_NUMBERS:
        raise ValueError(
            f"the result has {len(outcome.numbers)} numbers, more than the {MAX_NUMBERS} that "
            "can be read; ask per month or per all, for a shorter period, or for fewer parts"
        )
    asked = [method, options, data_ids, [chosen.fetched_at for _, chosen in loaded]]
    result_id = hashlib.sha256(json.dumps(asked, sort_keys=True, default=str).encode()).hexdigest()
    result_id = result_id[:8]
    numbers = [
        StoredNumber(**n.model_dump(), ref=f"res:{result_id}:{n.key}") for n in outcome.numbers
    ]
    notes = list(dict.fromkeys([note for _, c in loaded for note in c.notes] + outcome.notes))
    keep(conn, result_id, method, {**options, **extra}, data_ids, notes, numbers)
    return Result(result_id=result_id, method=method, numbers=numbers, notes=notes)


def keep(
    conn: sqlite3.Connection,
    result_id: str,
    method: str,
    options: dict[str, Any],
    data_ids: list[str],
    notes: list[str],
    numbers: list[StoredNumber],
) -> None:
    """Store a result so that each of its numbers can be found again by its ref."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(INSERT_RESULT, (result_id, method, json.dumps(options, default=str),
                                 json.dumps(data_ids), json.dumps(notes), now))  # fmt: skip
    conn.executemany(INSERT_NUMBER, [(n.ref, result_id, n.model_dump_json()) for n in numbers])
    conn.commit()


def number(conn: sqlite3.Connection, ref: str) -> StoredNumber | None:
    stored = conn.execute(NUMBER, (ref,)).fetchone()
    return StoredNumber.model_validate_json(stored["body"]) if stored else None
