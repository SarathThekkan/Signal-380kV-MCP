"""The calculations. Pure functions on the rows of a selection; the assistant writes none."""

import itertools
from collections.abc import Callable
from datetime import date, datetime, timedelta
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
    parts: list[str] = []  # the split_values asked for; empty means all parts
    missing: int = 0  # of the whole selection; used where the rows do not carry it
    doubtful: int = 0
    first: date | None = None  # Brussels days the data covers, needed for day and month rows
    last: date | None = None


def bucket_days(key: str) -> tuple[date, date]:
    """The first and last day of a day or month bucket."""
    first = date.fromisoformat(key if len(key) == 10 else f"{key}-01")
    if len(key) == 10:
        return first, first
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _after(ts: str, minutes: int) -> str:
    moment = datetime.fromisoformat(ts) + timedelta(minutes=minutes)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _span(s: Series, rows: list[dict[str, Any]]) -> tuple[str, str]:
    """From and to: UTC times for periods, Brussels days for day and month rows."""
    if s.step != "raw":
        first = bucket_days(min(r["bucket"] for r in rows))[0]
        last = bucket_days(max(r["bucket"] for r in rows))[1]
        return str(max(first, s.first or first)), str(min(last, s.last or last))
    latest = max(rows, key=lambda r: r["ts"])
    return min(r["ts"] for r in rows), _after(latest["ts"], latest["minutes"] or 0)


def _short(s: Series, row: dict[str, Any]) -> int:
    """The periods a day or month bucket has no value for."""
    if not row["minutes"] or row["bucket"] == max(r["bucket"] for r in s.rows):
        return 0  # the last bucket may still be running
    first, last = bucket_days(row["bucket"])
    first, last = max(first, s.first or first), min(last, s.last or last)
    low, high = (datetime(d.year, d.month, d.day, tzinfo=BRUSSELS).timestamp()
                 for d in (first, last + timedelta(days=1)))  # fmt: skip
    return max(0, int((high - low) // (row["minutes"] * 60)) - int(row["count"]))


def _filled(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows plus an empty one for every period that is not there."""
    found = list(rows)
    for split in {r["split"] for r in rows}:
        mine = [r for r in rows if r["split"] == split and r["minutes"]]
        for before, after in itertools.pairwise(mine):
            ts = _after(before["ts"], before["minutes"])
            while ts < after["ts"]:
                found.append({**before, "ts": ts, "value": None, "quality": None})
                ts = _after(ts, before["minutes"])
    return found


def _gaps(s: Series, rows: list[dict[str, Any]]) -> int:
    """Periods without a value: empty ones and ones that are not there at all."""
    if s.step != "raw":
        return s.missing if len(rows) == len(s.rows) else sum(_short(s, r) for r in rows)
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
            unit: str, missing: int | None = None) -> Number:  # fmt: skip
    start, end = _span(s, rows)
    gaps = _gaps(s, rows) if missing is None else missing
    return Number(key=key, label=label, value=round(value, 6), unit=unit, start=start, end=end,
                  missing=gaps, doubtful=_doubtful(s, rows))  # fmt: skip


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
    who = f"{prefix.split(':')[0]}, " if rows[0]["split"] and prefix else ""
    who = who if len({r["split"] for r in rows}) == 1 else ""
    gaps = sum(r["value"] is None for r in rows) if raw else None  # holes are filled already
    found = [_number(s, rows, f"{prefix}average", f"{who}Average, {s.name}", average, unit, gaps)]
    low, high = ("value", "value") if raw else ("low", "high")
    ends: list[tuple[str, str, Callable[..., dict[str, Any]], str]] = [
        ("lowest", "Lowest", min, low), ("highest", "Highest", max, high)
    ]  # fmt: skip
    for key, word, pick, name in ends:
        known = [r for r in filled if r[name] is not None]
        if known:
            at = pick(known, key=lambda r: r[name])
            label = f"{who}{word}, {s.name}"
            found.append(_number(s, [at], prefix + key, label, at[name], unit))
    return found


def summary(s: Series, per: Per = "all") -> Outcome:
    """Average, lowest and highest, for the whole selection or per calendar period."""
    numbers: list[Number] = []
    groups = _groups(s.rows)
    for prefix, group in groups[1:] if len(groups) > 1 else groups:  # parts are not mixed
        rows = _filled(group) if s.step == "raw" else group
        rows = sorted(rows, key=lambda r: str(r.get("ts") or r.get("bucket")))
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


def energy(mwh: float) -> tuple[float, str]:
    """MWh in the unit that reads best."""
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
    return [_number(s, rows, prefix + key, f"{who}{label}, {s.name}", *energy(mwh))
            for key, label, mwh in amounts]  # fmt: skip


def _sum(s: Series, rows: list[dict[str, Any]], prefix: str) -> list[Number]:
    name = "value" if s.step == "raw" else "total"
    amount = sum(r[name] * _hours(s, r) for r in rows if r[name] is not None)
    if s.reading is not None and s.reading.kind == "power":
        return [_number(s, rows, f"{prefix}energy", f"Energy, {s.name}", *energy(amount))]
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


def share_of_total(s: Series) -> Outcome:
    """Each part's energy and its percentage of all parts together."""
    if s.reading is None or s.reading.kind not in ("power", "energy"):
        raise ValueError("shares need a checked power or energy dataset")
    if s.parts:
        raise ValueError("shares need all parts: call get_data without split_values")
    parts = dict(_groups(s.rows)[1:])
    if not parts or s.reading.positive_means:
        raise ValueError("shares need several parts, such as fuels; flows have no shares")
    amounts = {
        name: sum(r[_column(s)] * _hours(s, r) for r in rows if r[_column(s)] is not None)
        for name, rows in ((k.rstrip(":"), v) for k, v in parts.items())
    }
    whole = sum(amounts.values())
    if whole <= 0:
        raise ValueError("there are no values to share")
    numbers = []
    for name in sorted(amounts, key=lambda n: -amounts[n]):
        rows = parts[f"{name}:"]
        made = energy(amounts[name])
        numbers.append(_number(s, rows, f"{name}:energy", f"{name}, energy", *made))
        share = 100 * amounts[name] / whole
        numbers.append(_number(s, rows, f"{name}:share", f"{name}, share", share, "%"))
    return Outcome(numbers=numbers, notes=[s.reading.note] if s.reading.note else [])


def _column(s: Series) -> str:
    return "value" if s.step == "raw" else "total"


def _one_flow(s: Series) -> None:
    if s.reading is None or s.reading.kind != "power":
        raise ValueError("this needs a checked power dataset")
    if len(_groups(s.rows)) > 1:
        raise ValueError("this needs one link or part; filter on one place")


def _absolute(s: Series, row: dict[str, Any]) -> tuple[float, int] | None:
    """The sum of the sizes of a row's values, and how many there are."""
    if s.step == "raw":
        return None if row["value"] is None else (abs(row["value"]), 1)
    if row["total"] is None:
        return None
    if row["negative"] is None:
        raise ValueError("use step raw: day and month rows here lose the direction")
    return row["total"] - 2 * row["negative"], row["count"]


def usage_rate(s: Series, capacity_mw: float, basis: str,
               per: Literal["all", "month"] = "all") -> Outcome:  # fmt: skip
    """The average size of the flow as a percentage of a capacity."""
    _one_flow(s)
    periods: dict[str, list[dict[str, Any]]] = {}
    for row in s.rows:
        periods.setdefault("" if per == "all" else _calendar(row, per) + ":", []).append(row)
    numbers = []
    for prefix, rows in sorted(periods.items()):
        sizes = [found for r in rows if (found := _absolute(s, r))]
        if not sizes:
            continue
        rate = 100 * sum(v for v, _ in sizes) / sum(n for _, n in sizes) / capacity_mw
        label = f"Average use of the capacity, {s.name}"
        numbers.append(_number(s, rows, f"{prefix}usage", label, rate, "%"))
    return Outcome(numbers=numbers, notes=[f"Capacity used: {basis}."])


def _stretches(rows: list[dict[str, Any]], below: float) -> list[list[dict[str, Any]]]:
    """Unbroken runs of periods under the level; a missing value or period ends a run."""
    found: list[list[dict[str, Any]]] = []
    for row in rows:
        if row["value"] is None or abs(row["value"]) >= below:
            continue
        last = found[-1][-1] if found else None
        if last and _after(last["ts"], last["minutes"]) == row["ts"]:
            found[-1].append(row)
        else:
            found.append([row])
    return found


def _lowest_of(s: Series, per: Per, word: str) -> Number | None:
    periods: dict[str, list[dict[str, Any]]] = {}
    for row in s.rows:
        periods.setdefault(_calendar(row, per), []).append(row)
    means = {
        key: sum(abs(r["value"]) for r in rows if r["value"] is not None)
        / sum(r["value"] is not None for r in rows)
        for key, rows in periods.items()
        if any(r["value"] is not None for r in rows)
    }
    if not means:
        return None
    key = min(means, key=lambda k: means[k])
    label = f"Lowest {word} by average size, {s.name}"
    return _number(s, periods[key], f"lowest_{word}", label, means[key], s.unit or "MW")


def lowest_periods(s: Series, below: float = 10.0, count: int = 5) -> Outcome:
    """The lowest day and month, and the longest stretches with almost no flow."""
    _one_flow(s)
    if s.step != "raw":
        raise ValueError("stretches need step raw")
    numbers = [n for per, word in (("day", "day"), ("month", "month"))
               if (n := _lowest_of(s, per, word))]  # type: ignore[arg-type]  # fmt: skip
    longest = sorted(_stretches(s.rows, below), key=len, reverse=True)[:count]
    for index, rows in enumerate(longest, start=1):
        hours = sum(r["minutes"] for r in rows) / 60
        label = f"Stretch below {below:g} MW, {s.name}"
        numbers.append(_number(s, rows, f"stretch{index}:hours", label, hours, "h"))
    note = "The data gives no reason for these periods."
    return Outcome(numbers=numbers, notes=[f"Almost no flow means below {below:g} MW.", note])
