"""Comparing periods, events and series. Pure functions, like methods.py."""

import statistics
from bisect import bisect_left
from datetime import UTC, date, datetime, timedelta
from typing import Any

from signal380.methods import Number, Outcome, Series, bucket_days
from signal380.rules import BRUSSELS

ENERGY = {"GWh": 1.0, "TWh": 1000.0}  # in GWh
WEEKS, MIN_POINTS, LATEST = 4, 20, 5
LONGEST = timedelta(days=367)


def day(text: str, end: bool = False) -> date:
    """The Brussels day of a number's start or end."""
    if len(text) <= 10:
        return bucket_days(text)[1 if end else 0]
    moment = datetime.fromisoformat(text) - timedelta(seconds=1 if end else 0)
    return moment.astimezone(BRUSSELS).date()


def _period(outcome: Outcome) -> tuple[date, date]:
    if not outcome.numbers:
        raise ValueError("there is nothing to compare")
    return (
        min(day(n.start) for n in outcome.numbers),
        max(day(n.end, end=True) for n in outcome.numbers),
    )


def _check_equal(a: tuple[date, date], b: tuple[date, date]) -> None:
    first, second = ((end - start).days + 1 for start, end in (a, b))
    if abs(first - second) <= 1:  # a leap day
        return
    days = min(first, second) - 1
    again = " and ".join(f"{s} to {s + timedelta(days=days)}" for s, _ in (a, b))
    raise ValueError(
        f"the periods differ: {first} days from {a[0]} and {second} days from {b[0]}; "
        f"ask for the same dates: {again}"
    )


def _changes(old: Number, new: Number) -> tuple[list[Number], str | None]:
    """Difference and percentage of one quantity, both in the later number's unit."""
    before = old.value * ENERGY.get(old.unit, 1) / ENERGY.get(new.unit, 1)
    after, label, turned = new.value, new.label, False
    if new.key.endswith("net") and ("Net import" in old.label) != ("Net import" in new.label):
        sign = 1 if "Net import" in new.label else -1  # both as net import
        after, before, turned = sign * after, -sign * before, True
        label = new.label.replace("Net export (from Belgium)", "net import (to Belgium)")
        label = label.replace("Net import", "net import")
    unit = "percentage points" if new.unit == "%" else new.unit

    def change(key: str, value: float, unit: str) -> Number:
        return Number(
            key=f"{new.key}:{key}", label=f"Change in {label}", value=round(value, 6),
            unit=unit, start=old.start, end=new.end, missing=old.missing + new.missing,
            doubtful=old.doubtful + new.doubtful,
        )  # fmt: skip

    found = [change("difference", after - before, unit)]
    if turned:
        return found, f"No percentage for {label}: the direction of the flow turned round."
    if new.unit == "%":
        return found, None
    if before == 0:
        return found, f"No percentage for {new.label}: the earlier value is zero."
    percent = 100 * (after - before) / abs(before)
    found.append(change("percent", percent, "%"))
    return found, None


def compare_periods(a: Outcome, b: Outcome) -> Outcome:
    """The later period minus the earlier one, for every quantity both have."""
    if _period(b)[0] < _period(a)[0]:
        a, b = b, a
    _check_equal(_period(a), _period(b))
    earlier = {n.key: n for n in a.numbers}
    numbers: list[Number] = []
    notes = []
    for new in b.numbers:
        if old := earlier.get(new.key):
            found, note = _changes(old, new)
            numbers += found
            notes += [note] if note else []
    if not numbers:
        raise ValueError("the two periods have no quantity in common")
    return Outcome(numbers=numbers, notes=notes)


def _values(s: Series) -> list[tuple[datetime, float, dict[str, Any]]]:
    if s.step != "raw":
        raise ValueError("this needs rows with step raw")
    if len({r["split"] for r in s.rows}) > 1:
        raise ValueError("this needs one link or part; filter on one")
    return [
        (datetime.fromisoformat(r["ts"]), r["value"], r) for r in s.rows if r["value"] is not None
    ]


class _Window:
    """Averages of a series over stretches of time; flows are turned into net import."""

    def __init__(self, s: Series) -> None:
        self.s, self.values = s, sorted(_values(s), key=lambda v: v[0])
        self.times = [at for at, _, _ in self.values]
        flow = bool(s.reading and s.reading.positive_means == "export")
        self.sign, self.name = (-1, "net_import") if flow else (1, "average")
        self.label = "Average net import (to Belgium)" if flow else "Average"

    def average(self, start: datetime, end: datetime, key: str) -> Number | None:
        low, high = start.astimezone(UTC), end.astimezone(UTC)
        inside = self.values[bisect_left(self.times, low) : bisect_left(self.times, high)]
        if not inside:
            return None
        minutes = inside[0][2]["minutes"] or 1
        expected = int((high - low).total_seconds() // (minutes * 60))
        return Number(
            key=key, label=f"{self.label}, {self.s.name}",
            value=round(self.sign * sum(v for _, v, _ in inside) / len(inside), 6),
            unit=self.s.unit or "unit not given", start=low.strftime("%Y-%m-%dT%H:%M:%SZ"),
            end=high.strftime("%Y-%m-%dT%H:%M:%SZ"), missing=max(0, expected - len(inside)),
            doubtful=sum(r["quality"] == "DataIssue" for _, _, r in inside),
        )  # fmt: skip


def _days(window: _Window, start: datetime, end: datetime) -> list[Number]:
    """Each day from the one before the event to the one after it."""
    day = start.astimezone(BRUSSELS).date() - timedelta(days=1)
    last = end.astimezone(BRUSSELS).date() + timedelta(days=1)
    found = []
    while day <= last:
        low = datetime(day.year, day.month, day.day, tzinfo=BRUSSELS)
        if number := window.average(low, low + timedelta(days=1), f"{day}:{window.name}"):
            found.append(number)
        day += timedelta(days=1)
    return found


def _normal(window: _Window, start: datetime, end: datetime, during: float) -> Outcome:
    """The same weekday and hours in the four weeks before."""
    earlier = []
    for week in range(1, WEEKS + 1):
        back = timedelta(days=7 * week)  # wall-clock time, so the hours stay the same
        number = window.average(start - back, end - back, f"week-{week}")
        if number and number.missing == 0:
            earlier.append(number)
    if not earlier:
        note = "No complete earlier week is in this selection; ask for four weeks before as well."
        return Outcome(numbers=[], notes=[note])
    low = min(earlier, key=lambda n: n.value)
    high = max(earlier, key=lambda n: n.value)
    numbers = [
        low.model_copy(update={"key": "normal:lowest", "label": f"Lowest, {low.label}"}),
        high.model_copy(update={"key": "normal:highest", "label": f"Highest, {high.label}"}),
    ]
    where = "inside" if low.value <= during <= high.value else "outside"
    note = (
        f"During the event the average is {where} the normal spread of "
        f"{len(earlier)} of {WEEKS} earlier weeks (same weekday and hours)."
    )
    return Outcome(numbers=numbers, notes=[note])


def around_event(s: Series, start: datetime, end: datetime) -> Outcome:
    """Before, during and after an event, next to the same hours of earlier weeks."""
    if end <= start:
        raise ValueError("the event ends before it starts")
    if end - start > LONGEST:
        raise ValueError("an event of more than a year is not looked at")
    start, end = start.astimezone(BRUSSELS), end.astimezone(BRUSSELS)
    window, length = _Window(s), end - start
    parts = [
        ("before", start - length, start),
        ("during", start, end),
        ("after", end, end + length),
    ]
    numbers = [n for key, a, b in parts if (n := window.average(a, b, f"{key}:{window.name}"))]
    during = next((n for n in numbers if n.key.startswith("during")), None)
    if during is None:
        raise ValueError("there are no values during the event")
    normal = _normal(window, start, end, during.value)
    return Outcome(numbers=numbers + _days(window, start, end) + normal.numbers, notes=normal.notes)


def _point(s: Series, key: str, label: str, row: dict[str, Any], value: float, unit: str) -> Number:
    end = datetime.fromisoformat(row["ts"]) + timedelta(minutes=row["minutes"] or 0)
    return Number(key=key, label=f"{label}, {s.name}", value=value, unit=unit, start=row["ts"],
                  end=end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  doubtful=int(row["quality"] == "DataIssue"))  # fmt: skip


def similar_events(s: Series, level: float) -> Outcome:
    """How often a level was reached: at or above it, or at or below a negative level."""
    values = _values(s)
    if not values:
        raise ValueError("there are no values to search")
    reached = [(v, r) for _, v, r in values if (v >= level if level >= 0 else v <= level)]
    first, last = (day(values[i][2]["ts"]) for i in (0, -1))
    unit = s.unit or "unit not given"
    count = Number(
        key="count", label=f"Periods that reached {level:g} {unit}, {s.name}",
        value=len(reached), unit="periods", start=str(first), end=str(last),
    )  # fmt: skip
    numbers = [count]
    if reached:
        largest = max(reached, key=lambda f: abs(f[0]))
        numbers.append(_point(s, "largest", "Largest", largest[1], largest[0], unit))
        for index, (v, row) in enumerate(reversed(reached[-LATEST:]), start=1):
            numbers.append(_point(s, f"latest{index}", "Reached", row, v, unit))
    note = f"Searched {first} to {last} only; {len(reached)} periods reached {level:g} {unit}."
    return Outcome(numbers=numbers, notes=[note])


def _keyed(s: Series) -> dict[str, float]:
    if not s.unit:
        raise ValueError(f"{s.name} has no unit, so it is not combined with other data")
    if len({r["split"] for r in s.rows}) > 1:
        raise ValueError("each series needs one link or part; filter on one")
    if s.step == "raw":
        return {r["ts"]: r["value"] for r in s.rows if r["value"] is not None}
    return {r["bucket"]: r["total"] / r["count"]
            for r in s.rows if r["total"] is not None and r["count"]}  # fmt: skip


def compare_series(many: list[Series]) -> Outcome:
    """Two to four series on the same time steps: averages, and a correlation for two."""
    if not 2 <= len(many) <= 4:
        raise ValueError("compare_series takes two to four data_ids")
    if len({s.step for s in many}) > 1:
        raise ValueError("the series need the same step")
    keyed = [_keyed(s) for s in many]
    shared = sorted(set.intersection(*(set(k) for k in keyed)))
    if not shared:
        raise ValueError("the series have no time in common")
    first, last = shared[0], shared[-1]
    if many[0].step != "raw":
        first, last = str(bucket_days(first)[0]), str(bucket_days(last)[1])
    numbers = [
        Number(key=f"s{i}:average", label=f"Average, {s.name}", unit=s.unit or "",
               value=round(statistics.fmean(k[t] for t in shared), 6), start=first, end=last)
        for i, (s, k) in enumerate(zip(many, keyed, strict=True), start=1)
    ]  # fmt: skip
    notes = [f"{len(shared)} time steps are in all series."]
    columns = [[k[t] for t in shared] for k in keyed]
    if len(many) != 2 or len(shared) < MIN_POINTS or any(len(set(c)) < 2 for c in columns):
        notes.append(
            f"No correlation: it needs two changing series and {MIN_POINTS} shared points."
        )
    else:
        r = round(statistics.correlation(*columns), 6)
        numbers.append(
            Number(
                key="correlation",
                label="Correlation",
                value=r,
                unit="-1 to 1",
                start=first,
                end=last,
            )
        )
        notes.append("This does not show a cause.")
    return Outcome(numbers=numbers, notes=notes)
