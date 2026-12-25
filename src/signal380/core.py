"""Stored series of sources other than Elia: downloaded when asked for, kept in market_value."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from signal380 import collect, sources
from signal380.rules import BRUSSELS, midnight, moment, text

MAX_DOWNLOADS, WINDOW = 20, timedelta(minutes=10)
FRESH, SETTLED = timedelta(minutes=60), timedelta(days=45)
FIRST = date(2015, 1, 5)  # the start of the ENTSO-E Transparency Platform
WHOLE_FILE = ("1960-01-01", "9999-12-31")  # a file holds all its history
PUBLISHED_AFTER = timedelta(days=45)  # a month appears early in the next one
NO_TOKEN = "This needs the free ENTSO-E token. You can add it in Settings."  # noqa: S105  # nosec B105

STORED = """SELECT fetched_at, "end" FROM chunk WHERE dataset_id = ? AND field = 'value'
AND filters = '{}' AND step = 'raw' AND start <= ? AND "end" >= ? ORDER BY fetched_at DESC"""
RECENT = "SELECT COUNT(*) FROM chunk WHERE fetched_at > ?"
CHUNK = "INSERT INTO chunk VALUES (?, 'value', '{}', 'raw', ?, ?, ?)"


def monthly(source_id: str) -> bool:
    """Whether the source gives one value per month, as a file with all of its history."""
    return sources.load_register()[source_id].format == "xlsx"


def _parts(start: date, end: date, today: date) -> Iterator[tuple[date, date]]:
    """Calendar years, the most the source gives at once, up to the day-ahead of tomorrow."""
    end = min(end, today + timedelta(days=1))
    for year in range(max(start, FIRST).year, end.year + 1):
        low, high = max(start, FIRST, date(year, 1, 1)), min(end, date(year, 12, 31))
        if low <= high:
            yield low, high


def _period(source: sources.Source, start: date, end: date) -> dict[str, str | int]:
    low, high = midnight(start), midnight(end + timedelta(days=1))
    return {**source.params, "periodStart": f"{low:%Y%m%d%H%M}", "periodEnd": f"{high:%Y%m%d%H%M}"}


class _Download:
    def __init__(self, conn: sqlite3.Connection, dataset_id: str, source: sources.Source,
                 fetch: collect.Fetch, raw_dir: Path, now: datetime) -> None:  # fmt: skip
        self.conn, self.dataset_id, self.source = conn, dataset_id, source
        self.fetch, self.raw_dir, self.now = fetch, raw_dir, now
        self.notes: list[str] = []

    def _fresh(self, fetched_at: str, end: str) -> bool:
        age = self.now - moment(fetched_at)
        if self.source.format == "xlsx":
            return age < timedelta(minutes=self.source.refresh_min)
        after = moment(fetched_at) - midnight(date.fromisoformat(end) + timedelta(days=1))
        closed = after > (SETTLED if self.source.provisional else timedelta())
        return closed or age < FRESH

    def _run(self, params: dict[str, str | int] | None) -> None:
        if self.conn.execute(RECENT, (text(self.now - WINDOW),)).fetchone()[0] >= MAX_DOWNLOADS:
            raise sources.SourceError("20 downloads in 10 minutes; wait and ask again")
        result = collect.run(self.source.id, self.conn, params, fetch=self.fetch,
                             raw_dir=self.raw_dir)  # fmt: skip
        if result.status not in ("ok", "unchanged"):
            raise sources.FetchError(f"{self.source.id}: {result.status}")

    def part(self, key: tuple[str, str], params: dict[str, str | int] | None) -> str:
        """Make one part available; returns when it was fetched."""
        stored = self.conn.execute(STORED, (self.dataset_id, *key)).fetchone()
        if stored and self._fresh(stored["fetched_at"], stored["end"]):
            return str(stored["fetched_at"])
        try:
            self._run(params)
        except sources.SourceError as error:
            if not stored:
                raise
            when = moment(stored["fetched_at"]).astimezone(BRUSSELS).strftime("%Y-%m-%d %H:%M")
            self.notes.append(f"the source did not answer ({error}); stored data of {when}")
            return str(stored["fetched_at"])
        self.conn.execute(CHUNK, (self.dataset_id, *key, text(self.now)))
        self.conn.commit()
        return text(self.now)


def fill(
    conn: sqlite3.Connection,
    dataset_id: str,
    source_id: str,
    start: date,
    end: date,
    *,
    fetch: collect.Fetch = sources.fetch,
    raw_dir: Path = sources.RAW_DIR,
    now: datetime | None = None,
) -> tuple[list[str], list[str]]:
    """Download what is not stored; returns when the parts were fetched, and notes. Without the
    key a source needs, only what is stored can be read."""
    now = now or datetime.now(UTC)
    source = sources.load_register()[source_id]
    download = _Download(conn, dataset_id, source, fetch, raw_dir, now)
    if not sources.is_set_up(source):
        series = dataset_id.removeprefix("core:")
        if not conn.execute("SELECT 1 FROM market_value WHERE series = ?", (series,)).fetchone():
            raise sources.SourceError(NO_TOKEN)
        return [text(now)], []
    if monthly(source_id):
        return [download.part(WHOLE_FILE, None)], download.notes
    today = now.astimezone(BRUSSELS).date()
    fetched = [
        download.part((low.isoformat(), high.isoformat()), _period(source, low, high))
        for low, high in _parts(start, end, today)
    ]
    return fetched or [text(now)], download.notes
