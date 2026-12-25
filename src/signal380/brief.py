"""Briefs from checked statements only. The assistant words a statement; the number behind it
comes from the database, and code writes value, unit, period and source after it."""

import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from signal380 import analysis, checker, dataset
from signal380.rules import BRUSSELS

Section = Literal["What changed", "Why it matters", "What comes next", "What we could not find"]
Label = Literal["fact", "interpretation", "influence", "scenario"]
SCENARIOS = "Possible, not certain"
ORDER = ("What changed", "Why it matters", "What comes next", SCENARIOS)
PREFIX = {"interpretation": "Interpretation: ", "influence": "Influence (not proven): "}
CAUSE = re.compile(
    r"\b(because|caused?|causes|causing|due to|led to|leads to|result(s|ed|ing)? (in|from)|"
    r"as a result|thanks to|owing to|driven by|drove)\b",
    re.IGNORECASE,
)
PREDICTS = re.compile(r"\b(will|next (day|week|month|year))\b", re.IGNORECASE)
WITH_UNIT = re.compile(r"(\d[\d,.]*)\s*(EUR/MWh|€/MWh|TWh|GWh|MWh|MW|%)")
MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
)  # fmt: skip
ISO_DATE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
WORD_DATE = re.compile(rf"\b(\d{{1,2}}) ({'|'.join(MONTHS)}) (20\d\d)\b", re.IGNORECASE)
YEAR = re.compile(r"\b(20\d\d)\b")
PLANT = re.compile(r"\b[A-Z]{3,}[ -]\d\w*\b")
RESULT = "SELECT method, options, data_ids, notes FROM result WHERE id = ?"
CHECKED = "SELECT COUNT(*) FROM result_number WHERE result_id = ? AND ref LIKE '%:before:%'"
SELECTION = "SELECT body FROM selection WHERE data_id = ?"


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=500)
    ref: str = Field(max_length=200)
    section: Section = "What changed"
    label: Label = "fact"


class Dropped(BaseModel):
    text: str
    why: str


class Brief(BaseModel):
    text: str
    kept: int
    dropped: list[Dropped]


class Known(BaseModel):
    """A stored number with what is known about where it came from."""

    number: analysis.StoredNumber
    method: str
    options: dict[str, Any]
    notes: list[str]
    data: list[dataset.Selection]


def look_up(conn: sqlite3.Connection, ref: str) -> Known | None:
    number = analysis.number(conn, ref)
    if number is None:
        return None
    row = conn.execute(RESULT, (ref.split(":")[1],)).fetchone()
    if row is None:
        return None
    found = [conn.execute(SELECTION, (i,)).fetchone() for i in json.loads(row["data_ids"])]
    data = [dataset.Selection.model_validate_json(f["body"]) for f in found if f]
    return Known(number=number, method=row["method"], options=json.loads(row["options"]),
                 notes=json.loads(row["notes"]), data=data)  # fmt: skip


def _dates(text: str) -> list[date]:
    found = []
    for year, month, day in ISO_DATE.findall(text):
        found.append((int(year), int(month), int(day)))
    for day, month, year in WORD_DATE.findall(text):
        found.append((int(year), MONTHS.index(month.capitalize()) + 1, int(day)))
    valid = []
    for year, month, day in found:
        try:
            valid.append(date(year, month, day))
        except ValueError:
            continue
    return valid


def _future(text: str, today: date) -> bool:
    later = any(int(y) > today.year for y in YEAR.findall(text))
    return later or bool(PREDICTS.search(text)) or any(d > today for d in _dates(text))


def _row(number: analysis.StoredNumber) -> dict[str, Any]:
    """The stored number in the shape the number check reads."""
    start, end, last = number.start, number.end, number.end
    if len(start) == len("2026-01-31"):
        start += "T12:00:00+00:00"
    if len(end) == len("2026-01-31"):
        end = last = end + "T12:00:00+00:00"
    else:
        last = (datetime.fromisoformat(end) - timedelta(seconds=1)).isoformat()
    value = number.value
    return {"value": value, "deviation": value, "ts": start, "start_ts": last, "end_ts": end}


def _numbers_ok(text: str, number: analysis.StoredNumber) -> bool:
    for name in PLANT.findall(number.label):
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    for year in {number.start[:4], number.end[:4]}:
        text = re.sub(rf"\b{year}\b(?!-)(?!\s*(?:[GTM]Wh|MW|EUR|€|%))", " ", text)
    return checker.numbers_backed(text, [_row(number)])


def _units_ok(text: str, unit: str) -> bool:
    known = unit.replace("€", "EUR")
    return all(u.replace("€", "EUR") == known for _, u in WITH_UNIT.findall(text))


def _refusal(conn: sqlite3.Connection, line: Line, known: Known, today: date) -> str | None:
    """Why a statement cannot be used; None if it can."""
    if known.method == "scenario" or line.label == "scenario":
        if known.method == "scenario" and line.label == "scenario":
            return None
        return "a what-if number needs the label scenario, and only such a number has it"
    number = known.number
    if CAUSE.search(line.text):
        return "names a cause, which no source here states"
    if _future(line.text, today):
        return "speaks about the future; use a scenario"
    checked = conn.execute(CHECKED, (line.ref.split(":")[1],)).fetchone()[0]
    if line.label == "influence" and not (known.options.get("influence_of") and checked):
        return "an influence needs a result with the three checks (option influence_of)"
    if not _units_ok(line.text, number.unit):
        return f"a unit does not match {line.ref}, which is in {number.unit}"
    if not _numbers_ok(line.text, number):
        given = ", ".join(checker.SIGNED.findall(line.text))
        return f"the numbers {given} are not all in {line.ref}: {number.value} {number.unit}"
    return None


def amount(value: float) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def period(number: analysis.StoredNumber) -> str:
    if len(number.start) == len("2026-01-31"):
        return f"{number.start} to {number.end[:10]}"
    start = datetime.fromisoformat(number.start).astimezone(BRUSSELS)
    end = datetime.fromisoformat(number.end).astimezone(BRUSSELS)
    if f"{start:%H:%M}" == f"{end:%H:%M}" == "00:00":  # whole days; the end is not included
        return f"{start:%Y-%m-%d} to {end - timedelta(days=1):%Y-%m-%d}"
    return f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} {end.tzname()}"


def facts(number: analysis.StoredNumber) -> list[str]:
    """Value, unit, period and what is wrong with the data, as code states them."""
    found = [f"{number.label}: {amount(number.value)} {number.unit}", period(number)]
    if number.missing:
        found.append(f"{number.missing} values missing")
    if number.doubtful:
        found.append(f"{number.doubtful} values marked doubtful by the source")
    return found


def origin(known: Known) -> str:
    """Where a what-if number comes from."""
    return str(known.options.get("sources", {}).get(known.number.ref, ""))


def _written(line: Line, known: Known) -> str:
    """The statement with the facts behind it."""
    if known.method == "scenario":
        return f"- {known.number.label} ({origin(known)})"
    sources = list(dict.fromkeys(f"{s.credit}, {s.source_url}" for s in known.data))
    behind = "; ".join(facts(known.number) + sources)
    text = f"- {PREFIX.get(line.label, '')}{line.text} ({behind})"
    if line.label == "influence":
        text += "".join(f"\n  - Note: {note}" for note in known.notes)
    return text


def checked(
    conn: sqlite3.Connection, lines: list[Line], today: date
) -> tuple[list[tuple[Line, Known]], list[Dropped]]:
    """The statements that may be used, with their facts, and the others with the reason."""
    kept, dropped = [], []
    for line in lines:
        known = look_up(conn, line.ref)
        why = "unknown ref" if known is None else _refusal(conn, line, known, today)
        if known is None or why:
            dropped.append(Dropped(text=line.text, why=why or "unknown ref"))
        else:
            kept.append((line, known))
    return kept, dropped


def free_text(items: list[str]) -> tuple[list[str], list[Dropped]]:
    """Titles and 'not found' items carry no ref, so they may state no figure and no cause."""
    kept, dropped = [], []
    for item in items:
        if WITH_UNIT.search(item) or CAUSE.search(item):
            dropped.append(Dropped(text=item, why="states a figure or a cause without a ref"))
        else:
            kept.append(" ".join(item.split())[:200])
    return kept, dropped


def make_brief(
    conn: sqlite3.Connection, title: str, lines: list[Line], not_found: list[str], today: date
) -> Brief:
    """A short text in fixed sections from the statements that pass."""
    kept, dropped = checked(conn, lines, today)
    titles, bad_title = free_text([title])
    missing, bad_items = free_text(not_found)
    text = [f"# {titles[0] if titles else 'Brief'}", f"As of {today.isoformat()}."]
    for section in ORDER:
        mine = [
            _written(line, known)
            for line, known in kept
            if (SCENARIOS if line.label == "scenario" else line.section) == section
        ]
        text += [f"\n## {section}", *mine] if mine else []
    if not kept:
        text.append("\nNo suitable data for these statements.")
    if missing:
        text += ["\n## What we could not find", *[f"- {item}" for item in missing]]
    return Brief(text="\n".join(text), kept=len(kept), dropped=dropped + bad_title + bad_items)
