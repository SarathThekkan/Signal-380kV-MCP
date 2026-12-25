"""How to read the data: everyday words for datasets and places (config/terms.yaml) and the meaning,
unit and direction of each dataset (config/readings.yaml)."""

import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, model_validator

from signal380 import sources

TERMS = sources.REGISTER.with_name("terms.yaml")
READINGS = sources.REGISTER.with_name("readings.yaml")
OUTLOOKS = sources.REGISTER.with_name("outlooks.yaml")
Kind = Literal[
    "power", "energy", "price", "cost", "capacity", "count", "share", "intensity", "messages"
]


def _split(text: str) -> list[str]:
    """The words of a text in small letters without accents."""
    letters = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in letters if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", plain)


class Term(BaseModel):
    words: list[str]
    means: str
    dataset: str
    field: str | None = None


class Place(BaseModel):
    words: list[str]
    field_values: dict[str, str]  # the value to filter on, per field; empty: all of Belgium
    capacity_mw: float | None = None
    source_url: str | None = None


class Terms(BaseModel):
    ignore: list[str]
    monthly: list[str]
    plans: list[str]
    terms: list[Term]
    places: list[Place]

    def words(self, text: str) -> frozenset[str]:
        """The words that count: without accents, plural -s and the words to ignore."""
        return frozenset(
            w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in _split(text)
            if w not in self.ignore
        )

    def matching(self, quantity: str) -> list[Term]:
        asked = self.words(quantity)
        return [t for t in self.terms if any(self.words(w) == asked for w in t.words)]

    def place(self, name: str) -> Place | None:
        asked = _split(name)  # nothing is ignored in a name: Belgium is a place too
        return next((p for p in self.places if any(_split(w) == asked for w in p.words)), None)


def load_terms(path: Path = TERMS) -> Terms:
    return Terms.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class Status(BaseModel):
    field: str
    keep: str


class Reading(BaseModel):
    """What one field of a dataset means, as checked by the owner."""

    dataset: str
    field: str | None
    kind: Kind
    split_by: str | None = None  # values of this field are kept apart
    split_values: int = 1  # how many there are
    unit: str | None = None  # only where the source gives none or a wrong one
    whole: dict[str, str] = {}  # rows that hold the total; the others are parts of it
    positive_means: Literal["export", "import"] | None = None
    warn_above: float | None = None  # a size that looks wrong
    sign: str | None = None  # what positive and negative values mean, for the reader
    note: str | None = None  # what a total or share of this dataset leaves out
    message_id: str | None = None
    version: str | None = None
    same_message: list[str] = []  # rows without a message_id that agree on these are one
    status: Status | None = None
    quality_field: str | None = None
    several_rows: bool = False  # more than one row per time: add them before anything else
    period_min: int | None = None  # only where the dataset has no resolutioncode
    source_url: str
    checked_on: date

    @model_validator(mode="after")
    def _complete(self) -> "Reading":
        if self.kind == "messages" and not (self.message_id and self.version and self.status):
            raise ValueError("messages need message_id, version and status")
        if self.kind == "power" and self.unit not in (None, "MW"):
            raise ValueError("power is read in MW")
        return self

    def with_whole(self, filters: dict[str, str]) -> dict[str, str]:
        """The reader's filters, and the total rows where the reader chose nothing."""
        return {**self.whole, **filters}


class _Readings(BaseModel):
    readings: list[Reading]


def load_readings(path: Path = READINGS) -> dict[tuple[str, str | None], Reading]:
    found: dict[tuple[str, str | None], Reading] = {}
    rows = _Readings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).readings
    for row in rows:
        if (row.dataset, row.field) in found:
            raise ValueError(f"{row.dataset} {row.field} is listed twice")
        found[(row.dataset, row.field)] = row
    return found


def unit_of(reading: Reading, source_unit: str | None) -> str | None:
    """The unit of a field: the checked one, else the source's. Power must be MW."""
    unit = reading.unit or source_unit
    if reading.kind == "power" and unit != "MW":
        raise ValueError(f"{reading.dataset} {reading.field}: power is read in MW, not {unit}")
    return unit


class Outlook(BaseModel):
    """One published forecast, typed in by a person."""

    id: str
    quantity: str
    year: int
    low: float
    high: float
    unit: Literal["TWh per year"]
    change: Literal["more_generation", "less_generation", "more_demand", "less_demand"]
    publisher: str
    published_on: date
    source_url: str
    checked_on: date


class _Outlooks(BaseModel):
    outlooks: list[Outlook]


def load_outlooks(path: Path = OUTLOOKS) -> dict[str, Outlook]:
    rows = _Outlooks.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).outlooks
    return {row.id: row for row in rows}
