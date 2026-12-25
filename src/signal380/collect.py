"""Collectors: Elia Open Data (JSON) into market_value, RSS feeds into document. Which fields
become which series is in sources.yaml."""

import hashlib
import re
import sqlite3
import xml.etree.ElementTree as ET  # nosec B405 - DTDs are refused before parsing
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
)

from signal380 import db, sources, xlsx
from signal380.rules import BRUSSELS
from signal380.scrub import scrub
from signal380.sources import Source

PARAMS: dict[str, str | int] = {"limit": 96, "order_by": "datetime desc"}
VALIDATED = "Validated"
VALIDATION_DAY = 15  # a month is validated after the 15th of the next one
MAX_POINTS = 10_000
OTHER_SOURCE = """SELECT 1 FROM market_value m JOIN fetch_log f ON f.id = m.fetch_id
WHERE m.series = ? AND m.ts = ? AND f.source_id <> ?"""
Fetch = Callable[..., sources.Raw]
NUMBER = TypeAdapter(float | None)
RESOLUTION = re.compile(r"PT(\d+)([MH])")  # ISO 8601 period: PT15M, PT1H


class Record(BaseModel):
    model_config = ConfigDict(extra="allow")  # the source's own fields are read via the register
    datetime: AwareDatetime  # a time without a zone is refused, never guessed
    resolutioncode: str = "PT15M"


class Reply(BaseModel):
    results: list[Record]


class RunResult(BaseModel):
    status: str
    rows: int
    fetch_id: str


def _json(body: bytes) -> list[Record]:
    return Reply.model_validate_json(body).results


def _utc(ts: datetime) -> str:
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def period_minutes(code: str) -> int:
    if not (m := RESOLUTION.fullmatch(code)):
        raise ValueError(f"unknown resolution: {code}")
    return int(m[1]) * (60 if m[2] == "H" else 1)


def _field(rec: Record, name: str) -> Any:
    if rec.model_extra is None or name not in rec.model_extra:
        raise ValueError(f"field missing in reply: {name}")
    return rec.model_extra[name]


def _provisional(rec: Record, source: Source, fetched_at: str) -> int:
    if source.provisional is not None:
        return int(source.provisional)
    if source.quality_field:
        return int(_field(rec, source.quality_field) != VALIDATED)
    due = (rec.datetime.year + rec.datetime.month // 12, rec.datetime.month % 12 + 1)
    return int(fetched_at <= f"{due[0]}-{due[1]:02d}-{VALIDATION_DAY}T23:59:59Z")


def _rows(records: list[Record], source: Source, raw: sources.Raw) -> list[dict[str, Any]]:
    rows = []
    for rec in records:
        ts = _utc(rec.datetime)
        common = {
            "ts": ts,
            "resolution_min": period_minutes(rec.resolutioncode),
            "provisional": _provisional(rec, source, raw.fetched_at),
            "is_simulated": int(source.simulated_until is not None and ts < source.simulated_until),
            "fetch_id": raw.fetch_id,
        }
        for name, spec in source.series.items():
            value = NUMBER.validate_python(_field(rec, spec.field))
            rows.append({"series": name, "value": value, "unit": spec.unit, **common})
    return rows


class Item(BaseModel):
    """One feed item. Text from a feed is data, never instructions."""

    url: str = Field(pattern=r"^https://\S+$", max_length=2000)
    title: str = Field(min_length=1, max_length=5000)  # EU act titles are long
    doc_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    text: str = Field(max_length=20_000)


class _Words(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[str] = []

    def handle_data(self, data: str) -> None:
        self.found.append(data)


def plain(markup: str) -> str:
    words = _Words()
    words.feed(markup)
    words.close()
    return scrub(" ".join("".join(words.found).split()))


def xml_root(body: bytes) -> ET.Element:
    # A DTD can expand without limit; a NUL means an encoding that would hide one from this check.
    if b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper() or b"\0" in body:
        raise ValueError("refused: the reply declares a DTD or is not UTF-8")
    try:
        return ET.fromstring(body)  # noqa: S314  # nosec B314
    except ET.ParseError as exc:
        raise ValueError("not XML") from exc


def _text(node: ET.Element, path: str) -> str:
    return node.findtext("/".join(f"{{*}}{part}" for part in path.split("/"))) or ""


def _period(period: ET.Element) -> list[Record]:
    """ENTSO-E leaves out a position whose value equals the one before it (curve type A03)."""
    start = datetime.fromisoformat(_text(period, "timeInterval/start"))
    end = datetime.fromisoformat(_text(period, "timeInterval/end"))
    code = _text(period, "resolution")
    step = timedelta(minutes=period_minutes(code))
    count = int((end - start) / step)
    given = {
        int(_text(p, "position")): {c.tag.rpartition("}")[2]: c.text for c in p}
        for p in period.iterfind("{*}Point")
    }
    if not 0 < count <= MAX_POINTS or 1 not in given or not all(1 <= i <= count for i in given):
        raise ValueError("positions do not fit the period")
    records, fields = [], given[1]
    for i in range(count):
        fields = given.get(i + 1, fields)
        values = {k: v for k, v in fields.items() if k != "position"}
        records.append(Record.model_validate(
            {**values, "datetime": start + i * step, "resolutioncode": code}))  # fmt: skip
    return records


def _xml(body: bytes) -> list[Record]:
    """An ENTSO-E market or load document; the first time series giving a period wins."""
    root = xml_root(body)
    if not root.tag.endswith(("}Publication_MarketDocument", "}GL_MarketDocument")):
        raise ValueError("not a data document")
    found: dict[datetime, Record] = {}
    for period in root.iterfind("{*}TimeSeries/{*}Period"):
        for record in _period(period):
            found.setdefault(record.datetime, record)
    return list(found.values())


MONTH = re.compile(r"(\d{4})M(\d{2})")
MONTHLY_SHEET = "Monthly Prices"


def _month(name: str) -> tuple[datetime, int]:
    """The start of a Brussels month, and its length in minutes."""
    year, month = int(name[:4]), int(name[5:])
    start = datetime(year, month, 1, tzinfo=BRUSSELS)
    end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=BRUSSELS)
    return start, int((end.timestamp() - start.timestamp()) // 60)


def _xlsx(body: bytes) -> list[Record]:
    """A table of months: two rows of names and units, then one row per month. A column is read
    by "name unit", so a changed unit is refused."""
    rows = xlsx.sheet(body, MONTHLY_SHEET, xml_root)
    first = next((i for i, r in enumerate(rows) if MONTH.fullmatch(r.get("A", ""))), 0)
    if first < 2:
        raise ValueError("no table of months")
    names, units = rows[first - 2], rows[first - 1]
    columns = {key: f"{name} {units.get(key, '')}" for key, name in names.items()}
    records = []
    for row in rows[first:]:
        if MONTH.fullmatch(row.get("A", "")):
            start, minutes = _month(row["A"])
            found = {
                name: None if row.get(key) in (None, "\u2026", "..") else row[key]
                for key, name in columns.items()
            }
            records.append(Record.model_validate(
                {**found, "datetime": start, "resolutioncode": f"PT{minutes}M"}))  # fmt: skip
    return records


# by the source's format
PARSERS: dict[str, Callable[[bytes], list[Record]]] = {
    "json": _json,
    "xml": _xml,
    "xlsx": _xlsx,
}


def _rss(body: bytes) -> list[Item]:
    root = xml_root(body)
    if root.tag != "rss":
        raise ValueError("not an RSS feed")
    return [
        Item(
            url=(i.findtext("link") or "").strip().replace("/./", "/", 1),
            title=plain(i.findtext("title") or ""),
            doc_date=parsedate_to_datetime(i.findtext("pubDate") or "").date().isoformat(),
            text=plain(i.findtext("description") or ""),
        )
        for i in root.findall("channel/item")
    ]


NEW_DOCUMENT = "INSERT OR IGNORE INTO document VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
COUNT_DOCUMENTS = "SELECT COUNT(*) FROM document WHERE source_id = ?"


def _default_params(source: Source) -> dict[str, str | int] | None:
    if source.format == "json":
        return PARAMS
    if source.format in ("rss", "xlsx"):
        return source.params or None
    # ENTSO-E needs a period: yesterday to the end of tomorrow, when day-ahead is published.
    midnight = datetime.now(BRUSSELS).replace(hour=0, minute=0, second=0, microsecond=0)
    days = (midnight - timedelta(days=1), midnight + timedelta(days=2))
    start, end = (f"{d.astimezone(UTC):%Y%m%d%H%M}" for d in days)
    return {**source.params, "periodStart": start, "periodEnd": end}


def _store_documents(conn: sqlite3.Connection, source: Source, raw: sources.Raw) -> int:
    rows = []
    for item in _rss(raw.body):
        key = hashlib.sha256(f"{source.id}|{item.url}".encode()).hexdigest()[:24]
        rows.append((key, source.id, item.url, item.title, item.doc_date, source.language,
                     item.text, raw.fetch_id))  # fmt: skip
    before = conn.execute(COUNT_DOCUMENTS, (source.id,)).fetchone()[0]
    db.insert(conn, NEW_DOCUMENT, rows)
    after: int = conn.execute(COUNT_DOCUMENTS, (source.id,)).fetchone()[0]
    return after - int(before)


def _wanted(conn: sqlite3.Connection, source: Source, row: dict[str, Any]) -> bool:
    """A fill_only value is kept if it exists and no other source gave this period."""
    if not source.series[row["series"]].fill_only:
        return True
    key = (row["series"], row["ts"], source.id)
    return row["value"] is not None and conn.execute(OTHER_SOURCE, key).fetchone() is None


def _store_values(conn: sqlite3.Connection, source: Source, raw: sources.Raw) -> int:
    found = _rows(PARSERS[source.format](raw.body), source, raw)
    rows = [r for r in found if _wanted(conn, source, r)]
    return db.upsert(conn, "market_value", rows, ("series", "ts")) if rows else 0


def run(
    source_id: str,
    conn: sqlite3.Connection,
    params: dict[str, str | int] | None = None,
    *,
    fetch: Fetch = sources.fetch,
    raw_dir: Path = sources.RAW_DIR,
    register: dict[str, Source] | None = None,
) -> RunResult:
    """Fetch (sources.fetch keeps the raw file and fetch_log row), parse and store. An HTTP error
    stays `error` in fetch_log; a reply of the wrong shape is marked `bad_response`; in both cases
    nothing is stored. A body equal to the last good fetch is `unchanged` and not parsed, unless
    `params` asks for a chosen period (a cut backfill may have logged it without storing it) or
    provisional depends on the fetch date (no quality field). `rows` = rows inserted or
    revised."""
    source = (register or sources.load_register())[source_id]
    feed = source.format == "rss"
    if not feed and source.format not in PARSERS:
        raise ValueError(f"no parser for format: {source.format}")
    asked = params or _default_params(source)
    raw = fetch(source_id, asked, conn=conn, raw_dir=raw_dir)
    if raw.status != 200:
        return RunResult(status="error", rows=0, fetch_id=raw.fetch_id)
    if raw.unchanged and (feed or source.quality_field) and not params:  # same body: nothing new
        return RunResult(status="unchanged", rows=0, fetch_id=raw.fetch_id)
    try:
        changed = (_store_documents if feed else _store_values)(conn, source, raw)
    except (ValidationError, ValueError) as exc:
        db.insert(
            conn,
            "UPDATE fetch_log SET status = 'bad_response', error = ? WHERE id = ?",
            (type(exc).__name__, raw.fetch_id),
        )
        return RunResult(status="bad_response", rows=0, fetch_id=raw.fetch_id)
    return RunResult(status="ok", rows=changed, fetch_id=raw.fetch_id)
