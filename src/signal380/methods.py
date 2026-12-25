"""The calculations. Pure functions on the rows of a selection; the assistant writes none."""

import itertools
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel

from signal380.readings import Reading
from signal380.rules import BRUSSELS

Per = Literal["all", "hour", "day", "week", "month"]
SUMMED = ("power", "energy", "cost", "count")  # the only kinds that may be added up
DOUBTFUL = "DataIssue"


class Number(BaseModel):
    key: str
    label: str
    value: float
    unit: str
    start: str
    end: str
    missing: int = 0
    doubtful: int = 0


class Outcome(BaseModel):
    numbers: list[Number]
    notes: list[str] = []


class Series(BaseModel):
    name: str
    unit: str | None
    reading: Reading | None
    step: Literal["raw", "day", "month"]
    rows: list[dict[str, Any]]
    missing: int = 0  # of the whole selection; used where the rows do not carry it
    doubtful: int = 0


def _after(ts: str, minutes: int) -> str:
    moment = datetime.fromisoformat(ts) + timedelta(minutes=minutes)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _span(rows: list[dict[str, Any]], raw: bool) -> tuple[str, str]:
    if not raw:
        return min(r["bucket"] for r in rows), max(r["bucket"] for r in rows)
    last = max(rows, key=lambda r: r["ts"])
    return min(r["ts"] for r in rows), _after(last["ts"], last["minutes"] or 0)


def _gaps(s: Series, rows: list[dict[str, Any]]) -> int:
    """Periods without a value: empty ones and ones that are not there at all."""
    if s.step != "raw":
        return s.missing
    found = sum(r["value"] is None for r in rows)
    for split in {r["split"] for r in rows}:
        mine = [r for r in rows if r["split"] == split and r["minutes"]]
        for before, after in itertools.pairwise(mine):
            apart = datetime.fromisoformat(after["ts"]) - datetime.fromisoformat(before["ts"])
            found += int(apart.total_seconds() // (before["minutes"] * 60)) - 1
    return found


def _doubtful(s: Series, rows: list[dict[str, Any]]) -> int:
    if s.step != "raw":
        return s.doubtful
    return sum(r["quality"] == DOUBTFUL for r in rows)


def _number(s: Series, rows: list[dict[str, Any]], key: str, label: str, value: float,
            unit: str) -> Number:  # fmt: skip
    start, end = _span(rows, s.step == "raw")
    return Number(key=key, label=label, value=round(value, 6), unit=unit, start=start, end=end,
                  missing=_gaps(s, rows), doubtful=_doubtful(s, rows))  # fmt: skip


def _groups(rows: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """All rows, and each part on its own when there are several."""
    splits = sorted({r["split"] for r in rows if r["split"]})
    found = [("", rows)]
    if len(splits) > 1:
        found += [(f"{name}:", [r for r in rows if r["split"] == name]) for name in splits]
    return found


def _calendar(row: dict[str, Any], per: Per) -> str:
    if "bucket" in row:
        if per not in ("day", "month") or len(row["bucket"]) < (10 if per == "day" else 7):
            raise ValueError(f"these rows are too coarse for per '{per}'; use step raw")
        return str(row["bucket"][: 10 if per == "day" else 7])
    moment = datetime.fromisoformat(row["ts"]).astimezone(BRUSSELS)
    if per == "week":
        year, week, _ = moment.isocalendar()
        return f"{year}-W{week:02d}"
    return moment.strftime({"hour": "%H", "day": "%Y-%m-%d", "month": "%Y-%m"}[per])


def _spread(s: Series, rows: list[dict[str, Any]], prefix: str) -> list[Number]:
    """Average, lowest and highest of one group."""
    raw, unit = s.step == "raw", s.unit or "unit not given"
    filled = [r for r in rows if (r["value"] if raw else r["total"]) is not None]
    if not filled:
        return []
    total = sum(r["value"] if raw else r["total"] for r in filled)
    count = len(filled) if raw else sum(r["count"] for r in filled)
    average = total / count
    found = [_number(s, rows, f"{prefix}average", f"Average, {s.name}", average, unit)]
    low, high = ("value", "value") if raw else ("low", "high")
    ends: list[tuple[str, str, Callable[..., dict[str, Any]], str]] = [
        ("lowest", "Lowest", min, low), ("highest", "Highest", max, high)
    ]  # fmt: skip
    for key, word, pick, name in ends:
        known = [r for r in filled if r[name] is not None]
        if known:
            at = pick(known, key=lambda r: r[name])
            found.append(_number(s, [at], prefix + key, f"{word}, {s.name}", at[name], unit))
    return found


def summary(s: Series, per: Per = "all") -> Outcome:
    """Average, lowest and highest, for the whole selection or per calendar period."""
    numbers: list[Number] = []
    for prefix, rows in _groups(s.rows):
        if per == "all":
            numbers += _spread(s, rows, prefix)
            continue
        periods: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            periods.setdefault(_calendar(row, per), []).append(row)
        for period in sorted(periods):
            numbers += _spread(s, periods[period], f"{prefix}{period}:")
    return Outcome(numbers=numbers)


def _signed(s: Series, rows: list[dict[str, Any]]) -> tuple[float, float]:
    """The sum of the positive and the sum of the negative values (as a positive amount)."""
    if s.step == "raw":
        values = [r["value"] * _hours(s, r) for r in rows if r["value"] is not None]
        return sum(v for v in values if v > 0), -sum(v for v in values if v < 0)
    positive = negative = 0.0
    for r in rows:
        if r["total"] is None:
            continue
        if r["negative"] is None:
            raise ValueError("direction needs rows with step raw, or a download by day or month")
        positive += (r["total"] - r["negative"]) * _hours(s, r)
        negative -= r["negative"] * _hours(s, r)
    return positive, negative


def _hours(s: Series, row: dict[str, Any]) -> float:
    """A power value times the length of its period is energy; other values are used as they are."""
    if s.reading is None or s.reading.kind != "power":
        return 1.0
    if not row["minutes"]:
        raise ValueError("the period length is not known, so power cannot become energy")
    return float(row["minutes"]) / 60


def _energy(mwh: float) -> tuple[float, str]:
    return (mwh / 1e6, "TWh") if abs(mwh) >= 1e6 else (mwh / 1e3, "GWh")


def _flows(s: Series, rows: list[dict[str, Any]], prefix: str) -> list[Number]:
    exports, imports = _signed(s, rows)
    who = f"{prefix[:-1]}, " if prefix else ""
    net = "Net import (to Belgium)" if imports >= exports else "Net export (from Belgium)"
    amounts = [
        ("import", "Import (to Belgium)", imports),
        ("export", "Export (from Belgium)", exports),
        ("net", net, abs(imports - exports)),
    ]  # fmt: skip
    return [_number(s, rows, prefix + key, who + label, *_energy(mwh))
            for key, label, mwh in amounts]  # fmt: skip


def _sum(s: Series, rows: list[dict[str, Any]], prefix: str) -> list[Number]:
    name = "value" if s.step == "raw" else "total"
    amount = sum(r[name] * _hours(s, r) for r in rows if r[name] is not None)
    if s.reading is not None and s.reading.kind == "power":
        return [_number(s, rows, f"{prefix}energy", f"Energy, {s.name}", *_energy(amount))]
    unit = s.unit or "unit not given"
    return [_number(s, rows, f"{prefix}total", f"Total, {s.name}", amount, unit)]


def total(s: Series) -> Outcome:
    """Energy of a power series (with import, export and net for flows), or the sum of amounts."""
    if s.reading is None:
        raise ValueError("a total needs a checked reading; this dataset is not checked yet")
    if s.reading.kind not in SUMMED:
        raise ValueError(f"values of kind '{s.reading.kind}' are not added up; use summary")
    if not any(r.get("value", r.get("total")) is not None for r in s.rows):
        raise ValueError("there are no values to add up")
    if s.reading.positive_means == "export":
        return Outcome(numbers=[n for p, rows in _groups(s.rows) for n in _flows(s, rows, p)])
    return Outcome(numbers=_sum(s, s.rows, ""))
