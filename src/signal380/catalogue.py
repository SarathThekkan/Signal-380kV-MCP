"""The catalogue: which datasets exist, what they hold and which dates they cover."""

import re
import sqlite3
from calendar import monthrange
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from signal380 import core, db, sources
from signal380.collect import plain
from signal380.readings import Place, Term, Terms, load_terms
from signal380.rules import BRUSSELS

ELIA = "elia_od_catalogue"
CORE = "core:"
PAGE = 100
NO_TOKEN = core.NO_TOKEN
MAX_AGE = timedelta(hours=24)
MAX_HITS = 5
MAX_CANDIDATES = 10  # each one may need a request of some seconds
LATE = timedelta(days=2)  # data that stops this short before the end of a period still fits
NO_DATA = "no suitable data"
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


def _keep(conn: sqlite3.Connection, datasets: list[Dataset], read: str) -> None:
    rows = [
        {"id": d.id, "source_id": d.source_id, "refreshed_at": read,
         "body": d.model_dump_json(exclude={"first", "last"})}
        for d in datasets
    ]  # fmt: skip
    db.upsert(conn, "dataset", rows, ("id",))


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
    _keep(conn, [*found, *_own()], now)
    db.insert(conn, "DELETE FROM dataset WHERE refreshed_at < ?", (now,))
    return len(found)


def ensure(
    conn: sqlite3.Connection, fetch: Fetch = sources.fetch, raw_dir: Path = sources.RAW_DIR
) -> None:
    """Read the catalogue if it is missing or a day old. An old one is used when the source
    does not answer."""
    read = conn.execute("SELECT MAX(refreshed_at) FROM dataset").fetchone()[0]
    if read and datetime.now(UTC) - datetime.fromisoformat(read) < MAX_AGE:
        _keep(conn, _own(), read)  # an update of the tool may bring new ones
        return
    try:
        refresh(conn, fetch, raw_dir)
    except sources.SourceError:
        if not read:
            raise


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


def _stored_coverage(
    conn: sqlite3.Connection, dataset: Dataset, fetch: Fetch, raw_dir: Path
) -> tuple[str | None, str | None]:
    """A monthly file says itself what it holds. With a token, ENTSO-E can be asked for any day
    since it began; without one only what is stored counts."""
    source = sources.load_register()[dataset.source_id]
    if core.monthly(source.id):
        today = datetime.now(BRUSSELS).date()
        with suppress(sources.SourceError):  # the dates stored before are still true
            core.fill(conn, dataset.id, source.id, today, today, fetch=fetch, raw_dir=raw_dir)
    elif sources.is_set_up(source):
        return core.FIRST.isoformat(), datetime.now(BRUSSELS).date().isoformat()
    sql = "SELECT MIN(ts), MAX(ts) FROM market_value WHERE series = ?"
    first, last = conn.execute(sql, (dataset.id.removeprefix(CORE),)).fetchone()
    return first, last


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
        return _stored_coverage(conn, dataset, fetch, raw_dir)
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


class Hit(BaseModel):
    dataset_id: str
    title: str
    why: str
    first: str | None
    last: str | None
    url: str


class Miss(BaseModel):
    dataset_id: str
    title: str
    why: str


class Found(BaseModel):
    hits: list[Hit] = []
    near_misses: list[Miss] = []
    message: str = ""


class _Span(BaseModel):
    """The days a dataset covers, both included."""

    dataset_id: str
    first: date
    last: date


def _day(value: str) -> date:
    """The Brussels day of a stored time."""
    if len(value) == 10:
        return date.fromisoformat(value)
    return datetime.fromisoformat(value).astimezone(BRUSSELS).date()


def _said(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def _by_words(conn: sqlite3.Connection, quantity: str, terms: Terms) -> list[Term]:
    """Datasets with every word of the quantity in the title, then in the name or label of one
    field."""
    asked = terms.words(quantity)
    titles, fields = [], []
    for (dataset_id,) in conn.execute("SELECT id FROM dataset ORDER BY id").fetchall():
        dataset = load(conn, dataset_id)
        assert dataset is not None  # noqa: S101  # nosec B101  # the id was just read
        if asked <= terms.words(dataset.title):
            titles.append(Term(words=[], means=dataset.title, dataset=dataset_id))
            continue
        for f in dataset.fields:
            if asked <= terms.words(f.label) or asked <= terms.words(f.name):
                means = f.label or f.name
                fields.append(Term(words=[], means=means, dataset=dataset_id, field=f.name))
                break
    return titles + fields


def _place_note(dataset: Dataset, name: str | None, place: Place | None) -> tuple[bool, str]:
    """Whether the dataset holds the place, and what to say about it."""
    if name is None or (place and not place.field_values):
        return True, ""
    names = {f.name for f in dataset.fields}
    filters = [f"{k} = {v}" for k, v in (place.field_values if place else {}).items() if k in names]
    if not filters or place is None:
        return False, f"no separate values for {name}"
    note = f"; for {name} use {filters[0]}"
    if place.capacity_mw:
        note += f"; nominal capacity {place.capacity_mw:g} MW ({place.source_url})"
    return True, note


def _span(dataset_id: str, dates: tuple[str | None, str | None], terms: Terms) -> _Span | None:
    if dates[0] is None or dates[1] is None:
        return None
    last = _day(dates[1])
    if dataset_id in terms.monthly:
        last = last.replace(day=monthrange(last.year, last.month)[1])
    return _Span(dataset_id=dataset_id, first=_day(dates[0]), last=last)


def _date_problem(span: _Span, start: date, end: date, plans: bool, late: timedelta) -> str:
    """Why the dates do not fit the period, or an empty text."""
    if span.first > start:
        return f"starts on {_said(span.first)}"
    enough = span.last >= start if plans else span.last >= max(start, end - late)
    return "" if enough else f"ends on {_said(span.last)}"


def _in_parts(spans: list[_Span], start: date, end: date) -> str:
    """Datasets that follow each other and together cover the period, or an empty text."""
    parts: list[_Span] = []
    day = start
    while day <= end - LATE or not parts:
        fitting = [s for s in spans if s.first <= day <= s.last]
        if not fitting:
            return ""
        parts.append(max(fitting, key=lambda s: s.last))
        day = parts[-1].last + timedelta(days=1)
    if len(parts) < 2:
        return ""
    texts = [f"{parts[0].dataset_id} until {_said(parts[0].last)}"]
    texts += [f"{p.dataset_id} from {_said(b.last + timedelta(days=1))}"
              for b, p in pairwise(parts)]  # fmt: skip
    return f"No single dataset covers this period; search again for each part: {', '.join(texts)}."


def _log_gap(
    conn: sqlite3.Connection, quantity: str, place: str | None, start: date, end: date, why: str
) -> None:
    db.insert(
        conn,
        'INSERT INTO gap (asked_at, quantity, place, start, "end", role, why)'
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_now(), quantity, place or "", start.isoformat(), end.isoformat(), "", why),
    )


class _Search:
    """One search: checks each candidate and collects hits and near misses."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        place: str | None,
        terms: Terms,
        start: date,
        end: date,
        today: date,
        fetch: Fetch,
        raw_dir: Path,
    ) -> None:
        self.conn, self.place, self.terms = conn, place, terms
        self.fetch, self.raw_dir = fetch, raw_dir
        self.start = start
        self.until = end if start > today else min(end, today)  # no values from the future yet
        self.register = sources.load_register()
        self.known = terms.place(place) if place else None
        self.found = Found()
        self.spans: list[_Span] = []

    def _refusal(self, dataset: Dataset) -> str:
        """Why the source cannot be used, or an empty text."""
        source = self.register[dataset.source_id]
        if source.terms_status != "checked":
            return "terms of use not checked yet"
        if not sources.is_set_up(source):
            self.found.message = NO_TOKEN
            return NO_TOKEN
        return ""

    def _dates(self, dataset: Dataset) -> str:
        """Why the dates do not fit, or an empty text; a fitting or not, the span is kept."""
        dates = coverage(self.conn, dataset.id, self.fetch, self.raw_dir)
        dataset.first, dataset.last = dates
        span = _span(dataset.id, dates, self.terms)
        if span is None:
            return "no dates are known for this data"
        self.spans.append(span)
        monthly_file = dataset.id.startswith(CORE) and core.monthly(dataset.source_id)
        late = core.PUBLISHED_AFTER if monthly_file else LATE
        return _date_problem(span, self.start, self.until, dataset.id in self.terms.plans, late)

    def check(self, term: Term) -> None:
        dataset = load(self.conn, term.dataset)
        if dataset is None:  # Elia removed it
            return
        has_place, note = _place_note(dataset, self.place, self.known)
        problem = ("" if has_place else note) or self._refusal(dataset) or self._dates(dataset)
        if problem:
            miss = Miss(dataset_id=dataset.id, title=dataset.title, why=problem)
            self.found.near_misses.append(miss)
            return
        why = term.means + (f", field {term.field}" if term.field else "") + note
        why += f"; latest value: {_said(self.spans[-1].last)}"
        self.found.hits.append(Hit(dataset_id=dataset.id, title=dataset.title, why=why,
                                   first=dataset.first, last=dataset.last,
                                   url=dataset.url))  # fmt: skip


def find(
    conn: sqlite3.Connection,
    quantity: str,
    place: str | None,
    start: date,
    end: date,
    today: date,
    *,
    fetch: Fetch = sources.fetch,
    raw_dir: Path = sources.RAW_DIR,
) -> Found:
    """The datasets that hold a quantity for a place and a period. Without one, the message says
    so, near misses say why, and the search is recorded as a gap."""
    terms = load_terms()
    if not terms.words(quantity):
        raise ValueError("the quantity has no words to search for")
    if end < start:
        raise ValueError(f"the period starts on {start} but ends on {end}")
    search = _Search(conn, place, terms, start, end, today, fetch, raw_dir)
    candidates = terms.matching(quantity) or _by_words(conn, quantity, terms)
    for term in candidates[:MAX_CANDIDATES]:
        search.check(term)
    found = search.found
    del found.hits[MAX_HITS:]
    if not found.hits and not found.message:  # a missing token is not a gap
        found.message = _in_parts(search.spans, start, search.until)
        if not found.message:
            found.message = NO_DATA
            why = "; ".join(f"{m.dataset_id}: {m.why}" for m in found.near_misses)
            _log_gap(conn, quantity, place, start, end, why or "no dataset has these words")
    return found
