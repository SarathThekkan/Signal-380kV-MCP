"""get_data: download a dataset once per period, keep it, and select from it."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from signal380 import catalogue, core, sources
from signal380.core import FRESH, MAX_DOWNLOADS, SETTLED, WINDOW
from signal380.query import Fetch, Query, Row
from signal380.readings import load_readings, unit_of
from signal380.rules import BRUSSELS
from signal380.shape import (
    bucketed,
    midnight,
    missing_bucketed,
    missing_raw,
    moment,
    notes_for,
    public,
    text,
    trimmed,
)

Step = Literal["raw", "day", "month"]
MAX_YEARS = 3  # raw values only
MAX_ROWS = 200_000
PREVIEW = 20
NO_UNIT = "unit not given by the source"
CREDITS = {
    "elia": "Elia Open Data, CC BY 4.0",
    "entsoe": "ENTSO-E Transparency Platform",
    "worldbank": "World Bank, Commodity Price Data (The Pink Sheet), CC BY 4.0",
}
NUMBERS = ("int", "double")

STORED = """SELECT fetched_at, start, "end" FROM chunk
WHERE dataset_id = ? AND field = ? AND filters = ? AND step = ? AND start <= ? AND "end" >= ?
ORDER BY fetched_at DESC"""
RECENT = "SELECT COUNT(*) FROM chunk WHERE fetched_at > ?"
FORGET = """DELETE FROM data_row WHERE dataset_id = ? AND field = ? AND filters = ? AND step = ?
AND ts >= ? AND ts < ?"""
KEEP = "INSERT OR REPLACE INTO data_row VALUES (?, ?, ?, ?, ?, ?, ?, '')"
CHUNK = "INSERT INTO chunk VALUES (?, ?, ?, ?, ?, ?, ?)"
SELECT = """SELECT body FROM data_row WHERE dataset_id = ? AND field = ? AND filters = ?
AND step = ? AND ts >= ? AND ts < ? ORDER BY ts, split"""
CORE = """SELECT ts, resolution_min, value, provisional FROM market_value
WHERE series = ? AND ts >= ? AND ts < ? ORDER BY ts, revision"""


class Selection(BaseModel):
    data_id: str
    dataset_id: str
    field: str
    filters: dict[str, str]
    start: str
    end: str
    step: Step
    split_values: list[str] | None = None
    rows: int
    missing: int
    last_value_at: str | None
    unit: str | None
    sign: str | None = None
    source_url: str = ""
    credit: str = ""
    fetched_at: str
    quality: dict[str, int]
    notes: list[str]
    preview: list[dict[str, Any]]


def _query(conn: sqlite3.Connection, dataset_id: str, field: str, filters: dict[str, str],
           step: str) -> tuple[Query, str | None]:  # fmt: skip
    """The request to make and the unit; refuses what the dataset does not have."""
    found = catalogue.load(conn, dataset_id)
    if found is None:
        raise sources.SourceError(f"unknown dataset: {dataset_id}")
    fields = {f.name: f for f in found.fields}
    if unknown := [name for name in (field, *filters) if name not in fields]:
        raise sources.SourceError(
            f"unknown field: {', '.join(unknown)}; known: {', '.join(fields)}"
        )
    if fields[field].type not in NUMBERS:
        raise sources.SourceError(f"{field} is not a number")
    reading = load_readings().get((dataset_id, field))
    unit = unit_of(reading, fields[field].unit) if reading else fields[field].unit
    if unit in ("", "0", "-"):  # how the source writes that there is none
        unit = None
    if reading:
        filters = reading.with_whole(filters)
    return Query(dataset=found, reading=reading, field=field, filters=filters, step=step), unit


def _check_size(query: Query, start: date, end: date) -> None:
    if end < start:
        raise sources.SourceError("the end is before the start")
    if query.step != "raw":
        return
    days = (end - start).days + 1
    splits = query.reading.split_values if query.reading else 1
    if query.split in query.filters:
        splits = 1
    if days > MAX_YEARS * 365 + 1 or days * 96 * splits > MAX_ROWS:
        raise sources.SourceError("too much for one selection; use step 'day' or 'month'")


def _years(start: date, end: date) -> Iterator[tuple[date, date]]:
    for year in range(start.year, end.year + 1):
        yield max(start, date(year, 1, 1)), min(end, date(year, 12, 31))


class _Store:
    """The stored rows of one query, and the downloads that fill them."""

    def __init__(self, conn: sqlite3.Connection, query: Query, stored_as: str, fetch: Fetch,
                 raw_dir: Path, now: datetime) -> None:  # fmt: skip
        self.conn, self.query, self.fetch, self.raw_dir, self.now = conn, query, fetch, raw_dir, now
        self.stored_as = stored_as  # the step the rows are kept in: parts are added up locally
        self.notes: list[str] = []

    def _key(self, start: date, end: date) -> tuple[str, str, str, str]:
        filters = json.dumps(self.query.filters, sort_keys=True)
        if self.stored_as != "raw":  # a part month is another total than a whole month
            filters += f"|{start}|{end}"
        return self.query.dataset.id, self.query.field, filters, self.stored_as

    def _bounds(self, start: date, end: date) -> tuple[str, str]:
        if self.stored_as == "raw":
            return text(midnight(start)), text(midnight(end + timedelta(days=1)))
        return "", "~"  # the key already names the period

    def _download(self, start: date, end: date) -> str:
        if self.conn.execute(RECENT, (text(self.now - WINDOW),)).fetchone()[0] >= MAX_DOWNLOADS:
            raise sources.SourceError("20 downloads in 10 minutes; wait and ask again")
        low, high = midnight(start), midnight(end + timedelta(days=1))
        send = self.query.model_copy(update={"step": self.stored_as}).send
        io = {"fetch": self.fetch, "conn": self.conn, "raw_dir": self.raw_dir}
        rows, fetched_at = send(low, high, **io)  # type: ignore[arg-type]
        reading = self.query.reading
        if self.stored_as != "raw" and reading and reading.positive_means:
            below, _ = send(low, high, negative_only=True, **io)  # type: ignore[arg-type]
            negative = {(r.key, r.split): r.value for r in below}
            rows = [r.model_copy(update={"negative": negative.get((r.key, r.split), 0.0)})
                    for r in rows]  # fmt: skip
        key = self._key(start, end)
        self.conn.execute(FORGET, (*key, *self._bounds(start, end)))
        self.conn.executemany(KEEP, [(*key, r.key, r.split, r.model_dump_json()) for r in rows])
        self.conn.execute(CHUNK, (*key, start.isoformat(), end.isoformat(), fetched_at))
        self.conn.commit()
        return fetched_at

    def _fresh(self, fetched_at: str, end: str) -> bool:
        fetched = moment(fetched_at)
        closed = fetched - midnight(date.fromisoformat(end)) > SETTLED
        return closed or self.now - fetched < FRESH

    def fill(self, start: date, end: date) -> str:
        """Make one year's part available; returns when it was fetched."""
        key = self._key(start, end)
        stored = self.conn.execute(STORED, (*key, start.isoformat(), end.isoformat())).fetchone()
        if stored and self._fresh(stored["fetched_at"], stored["end"]):
            return str(stored["fetched_at"])
        try:
            return self._download(start, end)
        except sources.FetchError as error:
            if not stored:
                raise
            when = moment(stored["fetched_at"]).astimezone(BRUSSELS).strftime("%Y-%m-%d %H:%M")
            self.notes.append(f"the source did not answer ({error}); stored data of {when}")
            return str(stored["fetched_at"])

    def read(self, start: date, end: date) -> list[Row]:
        stored = self.conn.execute(SELECT, (*self._key(start, end), *self._bounds(start, end)))
        return [Row.model_validate_json(r["body"]) for r in stored]


def _core(conn: sqlite3.Connection, series: str, start: date, end: date) -> list[Row]:
    """A series the collectors store, in the shape of downloaded rows; the last revision wins."""
    bounds = (text(midnight(start)), text(midnight(end + timedelta(days=1))))
    latest = {r["ts"]: r for r in conn.execute(CORE, (series, *bounds))}
    return [
        Row(key=ts, minutes=r["resolution_min"], value=r["value"],
            count=int(r["value"] is not None), empty=int(r["value"] is None),
            quality={"Provisional" if r["provisional"] else "Final": 1})
        for ts, r in latest.items()
    ]  # fmt: skip


def _load(
    conn: sqlite3.Connection,
    query: Query,
    start: date,
    end: date,
    *,
    fetch: Fetch | None,
    raw_dir: Path,
    now: datetime | None,
) -> tuple[list[Row], list[str], list[str]]:
    """The rows of a query, when their parts were fetched, and notes. Without `fetch` only
    what is stored is read."""
    now, step = now or datetime.now(UTC), query.step
    fetched, notes = [text(now)], list[str]()
    if query.dataset.id.startswith("core:"):
        if fetch:
            fetched, notes = core.fill(conn, query.dataset.id, query.dataset.source_id, start, end,
                                       fetch=fetch, raw_dir=raw_dir, now=now)  # fmt: skip
        found = _core(conn, query.dataset.id.removeprefix("core:"), start, end)
        local = True
    else:
        local = query.reading is not None and query.reading.several_rows
        store = _Store(conn, query, "raw" if local else step, fetch or sources.fetch, raw_dir, now)
        if fetch:
            fetched = [store.fill(a, b) for a, b in _years(start, end)]
        found = [r for a, b in _years(start, end) for r in store.read(a, b)]
        notes = store.notes
    if local and step != "raw":
        found = bucketed(found, step)
    return trimmed(found), fetched, notes


def _only(rows: list[Row], values: list[str]) -> list[Row]:
    known = sorted({r.split for r in rows if r.split})
    if rows and (unknown := [v for v in values if v not in known]):
        raise sources.SourceError(
            f"no suitable data for {', '.join(unknown)}; known: {', '.join(known)}"
        )
    return [r for r in rows if r.split in values]


def _provenance(query: Query) -> dict[str, str | None]:
    """Which way is positive, where it is from and whom to credit."""
    reading, found = query.reading, query.dataset
    return {
        "sign": reading.sign if reading else None,
        "source_url": reading.source_url if reading else found.url,
        "credit": CREDITS.get(found.source_id.split("_")[0], ""),
    }


def _whole_months(query: Query, start: date) -> date:
    """A monthly series has no finer step, and its first month counts in full."""
    if not query.dataset.id.startswith("core:") or not core.monthly(query.dataset.source_id):
        return start
    if query.step != "month":
        raise sources.SourceError("this series has one value per month; use step 'month'")
    return start.replace(day=1)


def get_data(
    conn: sqlite3.Connection,
    dataset_id: str,
    field: str,
    filters: dict[str, str],
    start: date,
    end: date,
    step: Step = "raw",
    fetch: Fetch = sources.fetch,
    raw_dir: Path = sources.RAW_DIR,
    now: datetime | None = None,
    split_values: list[str] | None = None,
) -> Selection:
    """Values of one field for Brussels days `start` to `end`, both included."""
    now = now or datetime.now(UTC)
    query, unit = _query(conn, dataset_id, field, filters, step)
    start = _whole_months(query, start)
    _check_size(query, start, end)
    rows, fetched, extra = _load(conn, query, start, end, fetch=fetch, raw_dir=raw_dir, now=now)
    if split_values:
        rows = _only(rows, split_values)
    if step == "raw" and len(rows) > MAX_ROWS:  # a dataset finer than a quarter-hour
        raise sources.SourceError("too much for one selection; use step 'day' or 'month'")
    today = now.astimezone(BRUSSELS).date()
    missing = 0
    if rows:
        missing = (missing_raw(rows, start) if step == "raw"
                   else missing_bucketed(rows, start, end, today))  # fmt: skip
    last = max((r.key for r in rows), default=None)
    listed = [public(r, step, query.split is not None) for r in rows]
    asked = [dataset_id, field, query.filters, str(start), str(end), step, split_values]
    quality: dict[str, int] = {}
    for row in rows:
        for mark, count in row.quality.items():
            quality[mark] = quality.get(mark, 0) + count
    found = Selection(
        data_id="d" + hashlib.sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()[:12],
        dataset_id=dataset_id, field=field, filters=query.filters, start=str(start), end=str(end),
        step=step, split_values=split_values, rows=len(rows), missing=missing,
        last_value_at=last, unit=unit,
        fetched_at=min(fetched), quality=quality, **_provenance(query),  # type: ignore[arg-type]
        notes=extra + notes_for(query, rows, missing, end, today) + ([] if unit else [NO_UNIT]),
        preview=listed[:PREVIEW],
    )  # fmt: skip
    conn.execute("INSERT OR REPLACE INTO selection VALUES (?, ?)",
                 (found.data_id, found.model_dump_json()))  # fmt: skip
    conn.commit()
    return found


def rows(conn: sqlite3.Connection, data_id: str) -> list[dict[str, Any]]:
    """All rows of a selection made with get_data."""
    stored = conn.execute("SELECT body FROM selection WHERE data_id = ?", (data_id,)).fetchone()
    if stored is None:
        raise sources.SourceError(f"unknown data_id: {data_id}")
    chosen = Selection.model_validate_json(stored["body"])
    query, _ = _query(conn, chosen.dataset_id, chosen.field, chosen.filters, chosen.step)
    start, end = date.fromisoformat(chosen.start), date.fromisoformat(chosen.end)
    found, _, _ = _load(conn, query, start, end, fetch=None, raw_dir=sources.RAW_DIR, now=None)
    if chosen.split_values:
        found = [r for r in found if r.split in chosen.split_values]
    return [public(r, chosen.step, query.split is not None) for r in found]
