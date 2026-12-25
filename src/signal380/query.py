"""One request to an Elia dataset: values per time (parts added up) or per day or month."""

import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from signal380 import sources
from signal380.catalogue import Dataset
from signal380.collect import period_minutes
from signal380.readings import Reading
from signal380.rules import BRUSSELS

FORMATS = {"day": "yyyy-MM-dd", "month": "yyyy-MM"}
Fetch = Callable[..., sources.Raw]


class Row(BaseModel):
    """One period (or bucket) and split, as stored."""

    key: str  # UTC time of the period, or the Brussels day or month
    split: str = ""
    minutes: int | None = None
    value: float | None = None  # the value of a period, the sum of a bucket
    count: int = 0  # periods with a value
    empty: int = 0  # periods the source gives without a value
    low: float | None = None
    high: float | None = None
    negative: float | None = None
    quality: dict[str, int] = {}


class _Reply(BaseModel):
    datetime: str | None = None
    bucket: str | None = None
    value: float | None = None
    given: int
    n: int
    low: float | None = None
    high: float | None = None
    resolutioncode: str | None = None


REPLIES = TypeAdapter(list[dict[str, Any]])


class Query(BaseModel):
    """What to ask: one field of one dataset, filtered, raw or per day or month."""

    dataset: Dataset
    reading: Reading | None
    field: str
    filters: dict[str, str]
    step: str

    @property
    def split(self) -> str | None:
        return self.reading.split_by if self.reading else None

    def _has(self, name: str) -> bool:
        return any(f.name == name for f in self.dataset.fields)

    def _where(self, start: datetime, end: datetime) -> str:
        time_field = self.dataset.time_field or ""
        kind = next(f.type for f in self.dataset.fields if f.name == time_field)
        low: date = start
        high: date = end
        if kind != "datetime":
            low, high = start.astimezone(BRUSSELS).date(), end.astimezone(BRUSSELS).date()
        parts = [f"{time_field}>=date'{low.isoformat()}'", f"{time_field}<date'{high.isoformat()}'"]
        for name, value in sorted(self.filters.items()):
            quoted = value.replace("\\", "\\\\").replace("'", "\\'")
            parts.append(f"{name}='{quoted}'")
        return " and ".join(parts)

    def params(self, start: datetime, end: datetime) -> dict[str, str | int]:
        time_field, f = self.dataset.time_field or "", self.field
        keys = [time_field]
        select = f"sum({f}) as value,count({f}) as given,count(*) as n"
        if self.step != "raw":
            keys = [f"date_format({time_field},'{FORMATS[self.step]}') as bucket"]
            select += f",min({f}) as low,max({f}) as high"
        keys += [name for name in (self.split, self._quality()) if name]
        keys += ["resolutioncode"] if self._has("resolutioncode") else []
        plain = [k for k in keys if " as " not in k]
        found: dict[str, str | int] = {
            "select": ",".join([*plain, select]),
            "group_by": ",".join(keys),
            "where": self._where(start, end),
            "limit": -1,
        }
        if self.step != "raw":
            found["timezone"] = "Europe/Brussels"
        return found

    def _quality(self) -> str | None:
        return self.reading.quality_field if self.reading else None

    def _minutes(self, code: str | None) -> int | None:
        if code:  # months and longer have no fixed number of minutes
            return period_minutes(code) if code.startswith("PT") else None
        return self.reading.period_min if self.reading else None

    def _row(self, item: dict[str, Any]) -> Row:
        reply = _Reply.model_validate(item)
        key = reply.bucket
        if self.step == "raw":
            stamp = str(item[self.dataset.time_field or ""])
            key = _utc(stamp)
        quality = item.get(self._quality() or "")
        parts_missing = self.step == "raw" and reply.given < reply.n
        nothing = reply.given == 0  # the source sums a period without values to 0
        return Row(
            key=key or "",
            split=str(item.get(self.split or "") or ""),
            minutes=self._minutes(reply.resolutioncode),
            value=None if parts_missing or nothing else reply.value,
            count=int(not parts_missing) if self.step == "raw" else reply.given,
            empty=int(parts_missing) if self.step == "raw" else reply.n - reply.given,
            low=reply.low,
            high=reply.high,
            quality={str(quality): 1 if self.step == "raw" else reply.n} if quality else {},
        )

    def _one_value_per_time(self, items: list[dict[str, Any]]) -> None:
        """Rows with one time are only added up where adding has a meaning."""
        adds = self.reading is not None and self.reading.kind in (
            "power", "energy", "capacity", "count", "cost"
        )  # fmt: skip
        if not adds and self.step == "raw" and any(i.get("n", 1) > 1 for i in items):
            raise sources.SourceError("several rows for one time; add a filter")

    def send(
        self,
        start: datetime,
        end: datetime,
        *,
        fetch: Fetch,
        conn: sqlite3.Connection,
        raw_dir: Path,
        negative_only: bool = False,
    ) -> tuple[list[Row], str]:
        """The rows of [start, end) and when they were fetched."""
        params = self.params(start, end)
        if negative_only:
            params["where"] = f"{params['where']} and {self.field}<0"
        raw = fetch("elia_od_catalogue", params, path=f"{self.dataset.id}/exports/json",
                    conn=conn, raw_dir=raw_dir)  # fmt: skip
        if raw.status != 200:
            raise sources.FetchError(f"HTTP {raw.status}")
        try:
            items = REPLIES.validate_json(raw.body)
            self._one_value_per_time(items)
            return merged(self._row(item) for item in items), raw.fetched_at
        except (ValidationError, KeyError) as exc:
            raise sources.FetchError(f"unexpected reply from {self.dataset.id}") from exc


def _utc(stamp: str) -> str:
    """'2026-12-01T00:00:00+00:00' or a plain date (Brussels midnight) as a UTC time."""
    moment = datetime.fromisoformat(stamp)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=BRUSSELS)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pick(choose: Callable[..., float], a: float | None, b: float | None) -> float | None:
    found = [v for v in (a, b) if v is not None]
    return choose(found) if found else None


def _add(a: Row, b: Row) -> Row:
    """Two groups of one period, split by quality mark."""
    if a.minutes != b.minutes:
        raise sources.FetchError("the resolution changes inside a period; use step raw")
    return a.model_copy(update={
        "value": _pick(sum, a.value, b.value), "count": a.count + b.count,
        "empty": a.empty + b.empty, "low": _pick(min, a.low, b.low),
        "high": _pick(max, a.high, b.high),
        "quality": {k: a.quality.get(k, 0) + b.quality.get(k, 0) for k in {*a.quality, *b.quality}},
    })  # fmt: skip


def merged(rows: Any) -> list[Row]:
    found: dict[tuple[str, str], Row] = {}
    for row in rows:
        at = (row.key, row.split)
        found[at] = _add(found[at], row) if at in found else row
    return [found[at] for at in sorted(found)]
