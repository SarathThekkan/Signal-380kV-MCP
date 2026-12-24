"""The structured Answer, and the check of each statement against the row it cites (FR12, FR13).
What its row does not support is dropped; only render.py turns the result into text."""

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel

from signal380.rules import BRUSSELS
from signal380.sources import load_register

TOLERANCE = 0.005  # values are compared at two decimals
PERIODS = re.compile(r"\b(15[- ]minute|24[- ]hour)s?\b", re.IGNORECASE)  # lengths, not data
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
SIGNED = re.compile(rf"(?:(?<![\w.,])[-\u2212])?(?:{NUMBER.pattern})")


class Statement(BaseModel):
    text: str
    value: float | None = None
    unit: str | None = None
    ref: str
    date: str
    provisional: bool
    label: Literal["fact", "interpretation", "possible_link", "prediction"]


class ModelAnswer(BaseModel):
    """What the model returns. Code checks it and renders it; the model writes no final text."""

    short_answer: str
    statements: list[Statement]
    not_found: list[str] = []
    settings_used: dict[str, Any] = {}
    declined: bool = False  # a question about a private individual


class Evidence(BaseModel):
    source_id: str
    fetched_at: str
    ts: str
    is_simulated: bool = False
    value: float | None = None  # render.py writes it on the line
    unit: str | None = None
    url: str = ""  # claims only: the document and its exact words
    quote: str = ""


class Answer(ModelAnswer):
    evidence: dict[str, Evidence] = {}
    prompt_version: str = ""
    notices: list[str] = []  # written by code, never by the model
    last_updated: dict[str, str] = {}  # last good fetch of each source in not_found


def _times(row: dict[str, Any]) -> list[datetime]:
    """The row's start and end, each in UTC and in Brussels."""
    stamps = [row.get(k) for k in ("ts", "start_ts", "end_ts", "fetched_at")]
    utc = [datetime.fromisoformat(s) for s in stamps if s]
    return [*utc, *(t.astimezone(BRUSSELS) for t in utc)]


def _written(t: datetime) -> list[str]:
    """The ways a text may write this date or time."""
    day, month, year = t.day, f"{t:%B}", t.year
    th = "th" if 10 < day < 14 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return [
        f"{t:%Y-%m-%dT%H:%M:%SZ}", f"{t:%Y-%m-%dT%H:%M}", f"{t:%Y-%m-%d}",
        f"{t:%H:%M:%S}", f"{t:%H:%M}", f"{day} {month} {year}", f"{day}{th} {month} {year}",
        f"{month} {day}, {year}", f"{month} {day} {year}", f"{day} {month}", f"{day}{th} {month}",
        f"{month} {day}{th}", f"{month} {day}", f"{month} {year}", f"in {year}", f"{day}{th}",
    ]  # fmt: skip


def _without_dates(text: str, rows: list[dict[str, Any]]) -> str:
    """The text with the rows' own dates and times taken out as whole expressions."""
    known = {w for row in rows for t in _times(row) for w in _written(t)}
    for words in sorted(known, key=len, reverse=True):
        text = re.sub(rf"(?<![\d.,]){re.escape(words)}(?!\d|[.,]\d)", " ", text, flags=re.I)
    return text


def _backing(row: dict[str, Any]) -> set[float]:
    """The numbers a text about this row may state, with their sign."""
    keys = ("value", "reference_value", "deviation")
    numbers = {float(row[k]) for k in keys if row.get(k) is not None}
    if row.get("deviation") is not None:
        numbers.add(abs(float(row["deviation"])))  # "fell by X"
    for key in ("quote", "doc_title"):  # a claim's own words back the numbers in them
        for pattern in (NUMBER, SIGNED):
            found = pattern.findall(row.get(key, ""))
            numbers |= {float(n.replace(",", "").replace("\u2212", "-")) for n in found}
    return numbers


def _numbers_backed(text: str, rows: list[dict[str, Any]]) -> bool:
    """True if each number in the text is a row's date or time, or one of its values rounded to
    the decimals written."""
    allowed: set[float] = set().union(*[_backing(r) for r in rows])
    for token in SIGNED.findall(_without_dates(PERIODS.sub("", text), rows)):
        plain = token.replace(",", "").replace("\u2212", "-")
        decimals = len(plain.partition(".")[2])
        if not any(abs(round(a, decimals) - float(plain)) < 1e-9 for a in allowed):
            return False
    return True


def _date_matches(given: str, ts: str) -> bool:
    """The same instant, or for a date without a time the row's UTC or Brussels date."""
    if not ts:
        return False
    row = datetime.fromisoformat(ts)
    try:
        if len(given) == len("2026-01-31"):
            return date.fromisoformat(given) in (row.date(), row.astimezone(BRUSSELS).date())
        when = datetime.fromisoformat(given)
    except ValueError:
        return False
    return when.tzinfo is not None and when == row


def _supported(s: Statement, row: dict[str, Any]) -> bool:
    if s.value is not None:
        known = row.get("value")
        if known is None or abs(s.value - known) > TOLERANCE or s.unit != row.get("unit"):
            return False
    return (
        _date_matches(s.date, row.get("ts", ""))
        and s.provisional == bool(row.get("provisional", False))
        and _numbers_backed(s.text, [row])
    )


def check(
    answer: ModelAnswer | None, tool_results: dict[str, dict[str, Any]], version: str = ""
) -> Answer:
    """`tool_results` are the rows this question's tools returned, by ref. With no statement left
    the model's own words are dropped too, and render.py writes the not-found text."""
    if answer and answer.declined:
        return Answer(short_answer="", statements=[], declined=True, prompt_version=version)
    claimed = answer.statements if answer else []
    kept = [s for s in claimed if s.ref in tool_results and _supported(s, tool_results[s.ref])]
    rows = [tool_results[s.ref] for s in kept]
    whole = bool(kept) and len(kept) == len(claimed)  # else it may rest on a dropped one
    short = answer.short_answer if answer and whole else ""
    searched = sorted({r["source_id"] for r in tool_results.values()}) or list(load_register())
    return Answer(
        short_answer=short if _numbers_backed(short, rows) else "",
        statements=kept,
        not_found=[] if kept else searched,
        evidence={
            s.ref: Evidence(**{k: r[k] for k in Evidence.model_fields if k in r})
            for s, r in zip(kept, rows, strict=True)
        },
        prompt_version=version,
    )
