"""The catalogue: which datasets exist, what they hold and which dates they cover."""

import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from signal380 import db, sources
from signal380.collect import plain

ELIA = "elia_od_catalogue"
CORE = "core:"
PAGE = 100
MAX_AGE = timedelta(hours=24)
OWN_DATASETS = sources.REGISTER.with_name("datasets.yaml")
Shape = TypeVar("Shape", bound=BaseModel)


class Fetch(Protocol):
    def __call__(
        self,
        source_id: str,
        params: dict[str, str | int] | None = None,
        *,
        path: str = "",
        conn: sqlite3.Connection | None = None,
        raw_dir: Path = sources.RAW_DIR,
    ) -> sources.Raw: ...


class Field(BaseModel):
    name: str
    label: str = ""
    meaning: str = ""
    unit: str | None = None
    type: str = ""


class Dataset(BaseModel):
    id: str
    source_id: str
    title: str
    description: str = ""
    fields: list[Field] = []
    time_field: str | None = None
    first: str | None = None  # start of the first and of the last period
    last: str | None = None
    url: str = ""


class _Field(BaseModel):
    name: str
    label: str | None = None
    description: str | None = None
    type: str
    annotations: dict[str, Any] | None = None


class _Meta(BaseModel):
    title: str
    description: str | None = None


class _Metas(BaseModel):
    default: _Meta


class _Entry(BaseModel):
    dataset_id: str
    fields: list[_Field]
    metas: _Metas


class _Page(BaseModel):
    total_count: int
    results: list[_Entry]


class _Dates(BaseModel):
    first: str | None
    last: str | None


class _Coverage(BaseModel):
    results: list[_Dates]


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(markup: str | None) -> str:
    return plain((markup or "").replace("<", " <"))  # a tag also ends a word


def _unit(given: Any) -> str | None:
    """Elia sometimes writes "0" as a unit; a unit has a letter or a sign."""
    return str(given) if re.search(r"[^\W\d_]|[€%°]", str(given or "")) else None


def _dataset(entry: _Entry) -> Dataset:
    fields = [
        Field(name=f.name, label=f.label or "", meaning=_text(f.description),
              unit=_unit((f.annotations or {}).get("unit")), type=f.type)
        for f in entry.fields
    ]  # fmt: skip
    return Dataset(
        id=entry.dataset_id,
        source_id=ELIA,
        title=_text(entry.metas.default.title),
        description=_text(entry.metas.default.description),
        fields=fields,
        time_field=next((f.name for f in fields if f.type in ("date", "datetime")), None),
        url=f"https://opendata.elia.be/explore/dataset/{entry.dataset_id}/",
    )


def _checked(raw: sources.Raw, shape: type[Shape]) -> Shape:
    if raw.status != 200:
        raise sources.FetchError(f"HTTP {raw.status}")
    try:
        return shape.model_validate_json(raw.body)
    except ValidationError as exc:
        raise sources.FetchError("the reply has an unexpected shape") from exc


def _own() -> list[Dataset]:
    data = yaml.safe_load(OWN_DATASETS.read_text(encoding="utf-8"))
    return [Dataset.model_validate(d) for d in data["datasets"]]


def refresh(
    conn: sqlite3.Connection, fetch: Fetch = sources.fetch, raw_dir: Path = sources.RAW_DIR
) -> int:
    """Read all descriptions; returns the number of Elia datasets. Nothing changes on a failure."""
    found: list[Dataset] = []
    total = 1
    while len(found) < total:
        params: dict[str, str | int] = {"limit": PAGE, "offset": len(found)}
        page = _checked(fetch(ELIA, params, conn=conn, raw_dir=raw_dir), _Page)
        if not page.results:
            raise sources.FetchError("the catalogue is incomplete")
        found += [_dataset(entry) for entry in page.results]
        total = page.total_count
    now = _now()
    rows = [
        {"id": d.id, "source_id": d.source_id, "refreshed_at": now,
         "body": d.model_dump_json(exclude={"first", "last"})}
        for d in [*found, *_own()]
    ]  # fmt: skip
    db.upsert(conn, "dataset", rows, ("id",))
    db.insert(conn, "DELETE FROM dataset WHERE refreshed_at < ?", (now,))
    return len(found)


def load(conn: sqlite3.Connection, dataset_id: str) -> Dataset | None:
    row = conn.execute("SELECT * FROM dataset WHERE id = ?", (dataset_id,)).fetchone()
    if row is None:
        return None
    dates = {"first": row["first"], "last": row["last"]}
    return Dataset.model_validate_json(row["body"]).model_copy(update=dates)


def _utc(value: str | None) -> str | None:
    """A time in UTC as we store it; a date without a time stays a date."""
    if value is None or len(value) == 10:
        return value
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _asked_today(conn: sqlite3.Connection, dataset_id: str) -> bool:
    row = conn.execute("SELECT coverage_at FROM dataset WHERE id = ?", (dataset_id,)).fetchone()
    if row[0] is None:
        return False
    return datetime.now(UTC) - datetime.fromisoformat(row[0]) < MAX_AGE


def coverage(
    conn: sqlite3.Connection,
    dataset_id: str,
    fetch: Fetch = sources.fetch,
    raw_dir: Path = sources.RAW_DIR,
) -> tuple[str | None, str | None]:
    """First and last time in the data. The source is asked at most once a day; when it does not
    answer, the dates known before are used."""
    dataset = load(conn, dataset_id)
    if dataset is None:
        raise ValueError(f"unknown dataset: {dataset_id}")
    if dataset_id.startswith(CORE):
        series = dataset_id.removeprefix(CORE)
        sql = "SELECT MIN(ts), MAX(ts) FROM market_value WHERE series = ?"
        first, last = conn.execute(sql, (series,)).fetchone()
        return first, last
    known = (dataset.first, dataset.last)
    if dataset.time_field is None or _asked_today(conn, dataset_id):
        return known
    select = f"min({dataset.time_field}) as first,max({dataset.time_field}) as last"
    path = f"{dataset_id}/records"
    try:
        raw = fetch(ELIA, {"select": select, "limit": 1}, path=path, conn=conn, raw_dir=raw_dir)
        dates = _checked(raw, _Coverage).results[0]
    except (sources.FetchError, IndexError) as exc:
        if known[1] is None:
            raise sources.FetchError(f"no dates for {dataset_id}: {exc}") from exc
        return known
    row = {"id": dataset_id, "first": _utc(dates.first), "last": _utc(dates.last),
           "coverage_at": _now()}  # fmt: skip
    db.upsert(conn, "dataset", [row], ("id",))
    return row["first"], row["last"]
