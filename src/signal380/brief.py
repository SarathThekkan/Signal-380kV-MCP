"""Briefs from checked statements only. The assistant words a statement; the number behind it
comes from the database, and code writes value, unit, period and source after it."""

import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from signal380 import analysis, checker, dataset, wording
from signal380.readings import load_readings
from signal380.rules import BRUSSELS

Section = Literal["What changed", "Why it matters", "What comes next", "What we could not find"]
Label = Literal["fact", "interpretation", "influence", "scenario"]
SCENARIOS = "Possible, not certain"
ORDER = ("What changed", "Why it matters", "What comes next", SCENARIOS)
UP = re.compile(
    r"\b(rose|rise[sn]?|up|increas\w+|higher|more(?! than)|grew|gain\w*)\b", re.IGNORECASE
)
DOWN = re.compile(
    r"\b(fell|falls?|fallen|down|decreas\w+|lower|less(?! than)|dropp?\w*|declin\w+)\b",
    re.IGNORECASE,
)
BELOW_ZERO = re.compile(r"([-\u2212]\s*|\bminus |\bnegative [^\d]{0,20})\d", re.IGNORECASE)
PREFIX = {"interpretation": "Interpretation: ", "influence": "Influence (not proven): "}
MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
)  # fmt: skip
ISO_DATE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
WORD_DATE = re.compile(rf"\b(\d{{1,2}}) ({'|'.join(MONTHS)}) (20\d\d)\b", re.IGNORECASE)
YEAR = re.compile(r"\b(20\d\d)\b")
PLANT = re.compile(r"\b[A-Z]{3,}[ -]\d\w*\b")
RESULT = "SELECT method, options, data_ids, notes FROM result WHERE id = ?"
CHECKED = "SELECT COUNT(*) FROM result_number WHERE result_id = ? AND ref LIKE '%:check:%'"
EFFECT = "SELECT COUNT(*) FROM result_number WHERE ref = ?"
SELECTION = "SELECT body FROM selection WHERE data_id = ?"


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=500)
    ref: str = Field(max_length=200)
    section: Section = "What changed"
    label: Label = "fact"

    _one_line = field_validator("text")(wording.one_line)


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
    return later or bool(wording.PREDICTS.search(text)) or any(d > today for d in _dates(text))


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
    """Every unit written after a number is the unit of the ref, in the same spelling."""
    spelled = {"€/MWh": "EUR/MWh", "percent": "%", "percentage point": "percentage points"}
    known = spelled.get(unit, unit)
    found = (m.group(0)[len(m.group(1)) :].strip() for m in wording.WITH_UNIT.finditer(text))
    return all(spelled.get(u, u) == known for u in found) and not wording.SPELLED.search(text)


def _sign_ok(text: str, number: analysis.StoredNumber) -> bool:
    """A negative value is not written as a positive one, nor a fall as a rise."""
    value = number.value
    if number.key.split(":")[-1] not in ("difference", "percent"):
        return value >= 0 or bool(BELOW_ZERO.search(text))
    if (value < 0 and UP.search(text)) or (value > 0 and DOWN.search(text)):
        return False
    return value >= 0 or bool(DOWN.search(text) or BELOW_ZERO.search(text))


def _unchecked(conn: sqlite3.Connection, ref: str, known: Known) -> bool:
    """An influence needs the earlier change, the other outages and the largest effect."""
    result_id = ref.split(":")[1]
    before = conn.execute(CHECKED, (result_id,)).fetchone()[0]
    effect = conn.execute(EFFECT, (f"res:{result_id}:largest_effect",)).fetchone()[0]
    return not (known.options.get("influence_of") and before and effect)


def _refusal(conn: sqlite3.Connection, line: Line, known: Known, today: date) -> str | None:
    """Why a statement cannot be used; None if it can."""
    if known.method == "scenario" or line.label == "scenario":
        if known.method == "scenario" and line.label == "scenario":
            return None
        return "a what-if number needs the label scenario, and only such a number has it"
    number = known.number
    if wording.CAUSE.search(line.text):
        return "names a cause, which no source here states"
    if _future(line.text, today):
        return "speaks about the future; use a scenario"
    if line.label == "influence" and _unchecked(conn, line.ref, known):
        return "an influence needs a result with the three checks (option influence_of)"
    if not _units_ok(line.text, number.unit):
        return f"a unit does not match {line.ref}, which is in {number.unit}"
    if not _sign_ok(line.text, number):
        return f"the direction or minus sign does not match {line.ref}: {number.value}"
    if not _numbers_ok(line.text, number):
        given = ", ".join(checker.SIGNED.findall(line.text))
        return f"the numbers {given} are not all in {line.ref}: {number.value} {number.unit}"
    return None


def amount(value: float) -> str:
    if value and abs(value) < 0.005:
        return f"{value:.2g}"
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


def _from_outages(number: analysis.StoredNumber) -> bool:
    key = number.ref.split(":", 2)[2]
    return key == "largest_effect" or key.startswith("other:")


def sources_of(known: Known) -> list[tuple[str, str, str, str, str]]:
    """Dataset, period, fetch time, credit and address behind a number."""
    if _from_outages(known.number):
        url = load_readings()[("ods202", None)].source_url
        fetched = str(known.options.get("outages_fetched_at", ""))
        span = f"{known.number.start} to {known.number.end}"
        return [("ods202 outage messages", span, fetched, dataset.CREDITS["elia"], url)]
    return [
        (" ".join([s.dataset_id, s.field, *s.filters.values(), *(s.split_values or [])]),
         f"{s.start} to {s.end}", s.fetched_at, s.credit, s.source_url)
        for s in known.data
    ]  # fmt: skip


def origin(known: Known) -> str:
    """Where a what-if number comes from."""
    return str(known.options.get("sources", {}).get(known.number.ref, ""))


def _written(line: Line, known: Known) -> str:
    """The statement with the facts behind it."""
    if known.method == "scenario":
        return f"- {known.number.label} ({origin(known)})"
    sources = list(dict.fromkeys(f"{credit}, {url}" for *_, credit, url in sources_of(known)))
    behind = "; ".join(facts(known.number) + sources)
    text = f"- {PREFIX.get(line.label, '')}{line.text} ({behind})"
    if line.label == "influence":
        text += "".join(f"\n  - Note: {note}" for note in known.notes)
    return text


def notes_of(kept: list[Known]) -> list[str]:
    """What limits the figures used: the notes of their results."""
    return list(dict.fromkeys(note for known in kept for note in known.notes))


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
        if wording.states_something(item):
            dropped.append(Dropped(text=item, why="states a figure, cause or forecast"))
        else:
            kept.append(wording.one_line(item)[:200])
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
    notes = notes_of([known for line, known in kept if line.label != "influence"])
    if notes:
        text += ["\n## Notes on the figures", *[f"- {note}" for note in notes]]
    if not kept:
        text.append("\nNo suitable data for these statements.")
    if missing:
        text += ["\n## What we could not find", *[f"- {item}" for item in missing]]
    return Brief(text="\n".join(text), kept=len(kept), dropped=dropped + bad_title + bad_items)
