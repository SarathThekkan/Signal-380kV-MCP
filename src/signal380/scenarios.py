"""What-if answers: if something happens, what may rise or fall, and by at most how much.
The sentences are written here, never by the assistant, and effects are not added up."""

import hashlib
import json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from signal380 import analysis, catalogue, messages, sources
from signal380.methods import energy
from signal380.readings import load_outlooks, load_readings
from signal380.rules import BRUSSELS

Target = Literal["net_import", "price"]
Origin = Literal["planned", "published", "trend", "user"]
Change = Literal["more_generation", "less_generation", "more_demand", "less_demand"]

# The only directions given; anything not listed here gets none.
DIRECTIONS: dict[Change, str] = {
    "more_generation": "fall",
    "less_generation": "rise",
    "more_demand": "rise",
    "less_demand": "fall",
}
OPPOSITE = {"rise": "fall", "fall": "rise"}
TARGETS: dict[Target, str] = {"net_import": "Belgian net imports", "price": "electricity prices"}
EVIDENCE: dict[Origin, str] = {
    "planned": "message_ids",
    "published": "outlook_id",
    "trend": "ref",
    "user": "mwh",
}
COULD_CHANGE = [
    "The weather, which moves demand and wind and solar output",
    "Fuel and carbon prices",
    "What neighbouring countries produce, use and export",
    "Changes to the plans used here; outage plans change often",
]
OLD = timedelta(days=548)  # 18 months
MOST = 6
TO_MWH = {"GWh": 1e3, "TWh": 1e6}


class Assumption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    change: Change
    origin: Origin
    message_ids: list[str] = Field(default=[], max_length=50)
    outlook_id: str | None = None
    ref: str | None = None
    mwh: float | None = Field(default=None, gt=0, le=1e9)

    @model_validator(mode="after")
    def _evidence(self) -> "Assumption":
        given = [name for name in EVIDENCE.values() if getattr(self, name)]
        if given != [EVIDENCE[self.origin]]:
            raise ValueError(f"origin '{self.origin}' needs {EVIDENCE[self.origin]} and no other")
        return self


class Effect(BaseModel):
    sentence: str
    at_most: analysis.StoredNumber
    origin_text: str
    warnings: list[str]


class Scenario(BaseModel):
    target: str
    period: str
    effects: list[Effect]
    could_change: list[str]


class _Size(BaseModel):
    mwh: float
    origin_text: str
    warnings: list[str] = []
    opposite: bool = False  # the change turned round, such as fewer outages than last year


class _Asked(BaseModel):
    start: date
    end: date
    today: date


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=BRUSSELS)


def _year_before(day: date) -> date:
    return day.replace(year=day.year - 1, day=min(day.day, 28) if day.month == 2 else day.day)


def _planned(
    conn: sqlite3.Connection, item: Assumption, asked: _Asked, fetch: catalogue.Fetch
) -> _Size:
    reading = load_readings()[("ods202", None)]
    found = messages.outages(analysis.messages_of_plants(conn, fetch), reading)
    named = set(item.message_ids)
    own = [o for o in found if named & set(o.message_ids)]
    if missing := named - {m for o in own for m in o.message_ids}:
        raise ValueError(f"no outage message that is still active: {', '.join(sorted(missing))}")
    low, high = _midnight(asked.start), _midnight(asked.end + timedelta(days=1))
    mwh = sum(messages.lost_mwh(o, low, high) for o in own)
    if not mwh:
        raise ValueError("these messages mean no lost energy in the period asked for")
    updated = max(o.updated for o in own)[:10]
    text = f"Planned: outage messages of Elia, last updated {updated}"
    if item.change != "less_generation":
        return _Size(mwh=mwh, origin_text=text)
    units = {o.unit for o in own}
    then = [_midnight(_year_before(d)) for d in (asked.start, asked.end + timedelta(days=1))]
    before = sum(messages.lost_mwh(o, *then) for o in found if o.unit in units)
    lost, unit = energy(before)
    note = (
        "Only the difference counts: the same plants lost "
        f"{lost:.1f} {unit} on the same dates a year earlier."
    )
    return _Size(mwh=abs(mwh - before), origin_text=text, warnings=[note], opposite=mwh < before)


def _published(item: Assumption, asked: _Asked) -> _Size:
    known = load_outlooks()
    found = known.get(item.outlook_id or "")
    if found is None:
        raise ValueError(f"unknown outlook_id; known: {', '.join(known)}")
    text = f"{found.publisher} expects (published {found.published_on}, {found.source_url})"
    notes = [f"The range is {found.low} to {found.high} {found.unit} in {found.year}."]
    if asked.today - found.published_on > OLD:
        notes.append("This is an older forecast: more than 18 months old.")
    if not asked.start.year <= found.year <= asked.end.year:
        notes.append(f"The forecast is for {found.year}, not for the period asked for.")
    return _Size(mwh=found.high * 1e6, origin_text=text, warnings=notes)


def _trend(conn: sqlite3.Connection, item: Assumption) -> _Size:
    found = analysis.number(conn, item.ref or "")
    if found is None or not found.key.endswith("difference") or found.unit not in TO_MWH:
        raise ValueError("a trend needs the ref of an energy difference from compare_periods")
    text = f"If it changes again as it did from {found.start} to {found.end} ({found.ref})"
    return _Size(mwh=abs(found.value) * TO_MWH[found.unit], origin_text=text)


def _size(
    conn: sqlite3.Connection, item: Assumption, asked: _Asked, fetch: catalogue.Fetch
) -> _Size:
    if item.origin == "planned":
        return _planned(conn, item, asked, fetch)
    if item.origin == "published":
        return _published(item, asked)
    if item.origin == "trend":
        return _trend(conn, item)
    return _Size(mwh=item.mwh or 0, origin_text="Your assumption")


def _sentence(target: Target, item: Assumption, size: _Size, amount: str, period: str) -> str:
    way = DIRECTIONS[item.change]
    way = OPPOSITE[way] if size.opposite else way
    if target == "price":
        return (
            f"If {item.name}, {TARGETS[target]} may {way} in {period}, other things being equal; "
            "the data gives no amount."
        )
    return f"If {item.name}, {TARGETS[target]} may {way} by at most {amount} in {period}."


def scenario(
    conn: sqlite3.Connection,
    target: Target,
    start: date,
    end: date,
    assumptions: list[Assumption],
    today: date,
    fetch: catalogue.Fetch = sources.fetch,
) -> Scenario:
    """One effect per assumption, each with its own ref."""
    if not 1 <= len(assumptions) <= MOST:
        raise ValueError("give one to six assumptions")
    if end < start or end <= today:
        raise ValueError("a scenario is about a future period")
    asked = _Asked(start=start, end=end, today=today)
    period = str(start.year) if (start.month, start.day, end.month, end.day) == (1, 1, 12, 31) \
        and start.year == end.year else f"{start} to {end}"  # fmt: skip
    question = [target, str(start), str(end), [a.model_dump() for a in assumptions], str(today)]
    result_id = hashlib.sha256(json.dumps(question, sort_keys=True).encode()).hexdigest()[:8]
    effects = []
    for index, item in enumerate(assumptions, start=1):
        size = _size(conn, item, asked, fetch)
        value, unit = energy(size.mwh)
        sentence = _sentence(target, item, size, f"{value:.1f} {unit}", period)
        number = analysis.StoredNumber(
            key=f"effect{index}", label=sentence, value=round(value, 6), unit=unit,
            start=str(start), end=str(end), ref=f"res:{result_id}:effect{index}",
        )  # fmt: skip
        effects.append(Effect(sentence=sentence, at_most=number, origin_text=size.origin_text,
                              warnings=size.warnings))  # fmt: skip
    kept = [e.at_most for e in effects]
    sources_of = {e.at_most.ref: e.origin_text for e in effects}
    options = {"target": target, "sources": sources_of}
    analysis.keep(conn, result_id, "scenario", options, [], [], kept)
    return Scenario(target=TARGETS[target], period=period, effects=effects,
                    could_change=COULD_CHANGE)  # fmt: skip
