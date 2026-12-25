"""What is done with rows once they are here: adding per day or month, counting gaps, notes."""

from collections.abc import Callable, Iterator
from datetime import date, timedelta
from typing import Any

from signal380.query import Query, Row, merged
from signal380.rules import BRUSSELS, midnight, moment, text

__all__ = ["bucketed", "midnight", "missing_bucketed", "missing_raw", "moment", "notes_for",
           "public", "text", "trimmed"]  # fmt: skip


def _evened(rows: list[Row], bucket: Callable[[Row], str]) -> Iterator[Row]:
    """A day or month with longer and shorter periods is cut into the shortest, so that its
    average is one over time: the day-ahead price went from hours to quarter-hours."""
    shortest: dict[str, int] = {}
    for r in rows:
        if r.minutes:
            shortest[bucket(r)] = min(r.minutes, shortest.get(bucket(r), r.minutes))
    for r in rows:
        minutes = shortest.get(bucket(r))
        if not r.minutes or not minutes or r.minutes == minutes:
            yield r
            continue
        for part in range(r.minutes // minutes):
            key = text(moment(r.key) + timedelta(minutes=part * minutes))
            yield r.model_copy(update={"key": key, "minutes": minutes})


def bucketed(rows: list[Row], step: str) -> list[Row]:
    """Quarter-hours added up per Brussels day or month."""
    width = 10 if step == "day" else 7

    def bucket(r: Row) -> str:
        return moment(r.key).astimezone(BRUSSELS).date().isoformat()[:width]

    return merged(
        r.model_copy(update={
            "key": bucket(r), "low": r.value, "high": r.value,
        })
        for r in _evened(rows, bucket)
    )  # fmt: skip


def _bucket_span(key: str) -> tuple[date, date]:
    first = date.fromisoformat(key if len(key) == 10 else f"{key}-01")
    if len(key) == 10:
        return first, first
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _periods(start: date, end: date, minutes: int) -> int:
    """How many periods the Brussels days hold; a day of the clock change has 23 or 25 hours."""
    seconds = (midnight(end + timedelta(days=1)) - midnight(start)).total_seconds()
    return int(seconds // (minutes * 60))


def missing_raw(rows: list[Row], start: date) -> int:
    """Periods without a value, from the start to the last value, for each split."""
    found = 0
    for split in {r.split for r in rows}:
        mine = [r for r in rows if r.split == split]
        minutes = mine[-1].minutes
        if minutes is None:
            found += sum(r.empty for r in mine)
            continue
        span = moment(mine[-1].key) - midnight(start)
        expected = int(span.total_seconds() // (minutes * 60)) + 1
        found += expected - sum(r.count for r in mine)
    return found


def _last_day(key: str) -> date:
    """The last Brussels day a period or bucket belongs to."""
    if len(key) <= 10:
        return _bucket_span(key)[1]
    return moment(key).astimezone(BRUSSELS).date()


def missing_bucketed(rows: list[Row], start: date, end: date, today: date) -> int:
    """Every day or month but the last is complete; in a finished last one, empty values count."""
    last = max(r.key for r in rows)
    found = 0
    for r in rows:
        first, final = _bucket_span(r.key)
        if r.key == last or r.minutes is None:
            found += r.empty if final < today else 0
        else:
            found += _periods(max(first, start), min(final, end), r.minutes) - r.count
    return found


def public(row: Row, step: str, split_by: bool) -> dict[str, Any]:
    split = row.split if split_by else None
    quality = next(iter(row.quality), None)
    if step == "raw":
        return {"ts": row.key, "minutes": row.minutes, "split": split, "value": row.value,
                "quality": quality}  # fmt: skip
    return {
        "bucket": row.key, "minutes": row.minutes, "split": split, "total": row.value,
        "negative": row.negative, "count": row.count, "low": row.low, "high": row.high,
    }  # fmt: skip


def trimmed(rows: list[Row]) -> list[Row]:
    """Without the empty periods after the last value."""
    last = max((r.key for r in rows if r.value is not None), default="")
    return [r for r in rows if r.key <= last]


def _wrong_looking(query: Query, rows: list[Row]) -> list[str]:
    limit = query.reading.warn_above if query.reading else None
    if limit is None:
        return []
    values = [v for r in rows for v in ((r.value,) if query.step == "raw" else (r.low, r.high))]
    if any(v is not None and abs(v) > limit for v in values):
        return [f"some values are above {limit:g} and look wrong; check them"]
    return []


def notes_for(query: Query, rows: list[Row], missing: int, end: date, today: date) -> list[str]:
    notes = []
    if missing:
        where = sorted({r.split for r in rows if r.empty and r.split})
        inside = f" (empty in: {', '.join(where)})" if where else ""
        notes.append(f"{missing} periods are missing, not zero{inside}")
    last = max((r.key for r in rows), default=None)
    if last and _last_day(last) < end:
        when = last
        if query.step == "raw":
            when = moment(last).astimezone(BRUSSELS).strftime("%Y-%m-%d %H:%M")
        notes.append(f"the last value is for {when}; later times have none yet")
    if last and query.step != "raw" and _last_day(last) >= today:
        notes.append(f"the last {query.step} is not complete")
    return notes + _wrong_looking(query, rows)
