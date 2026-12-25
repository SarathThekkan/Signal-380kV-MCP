"""The three checks behind "how did X influence Y". Pure functions."""

from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from signal380 import messages
from signal380.methods import Number, Outcome, Series, bucket_days, energy
from signal380.readings import load_readings
from signal380.rules import BRUSSELS

LOOK_BACK, OTHERS = timedelta(days=90), 8
SAME = 5.0  # percent; a smaller difference is "about the same"


def whole_day(value: Any) -> Any:
    """An end given as a date includes that day."""
    if isinstance(value, str) and len(value) == len("2026-01-31"):
        return (date.fromisoformat(value) + timedelta(days=1)).isoformat()
    return value


class Event(BaseModel):
    """The option influence_of: what is said to have had the influence."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=100)
    start: datetime
    end: datetime
    message_ids: list[str] = Field(default=[], max_length=50)
    units: list[str] = Field(default=[], max_length=20)  # plant names

    _end = field_validator("end", mode="before")(whole_day)


def _local(moment: datetime) -> datetime:
    return moment.astimezone(BRUSSELS) if moment.tzinfo else moment.replace(tzinfo=BRUSSELS)


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=BRUSSELS)


def _text(moment: datetime) -> str:
    return moment.astimezone(BRUSSELS).date().isoformat()


def _year_before(day: date) -> date:
    return day.replace(year=day.year - 1, day=min(day.day, 28) if day.month == 2 else day.day)


def _window(start: date) -> tuple[date, date]:
    """From 1 January, or 90 days if that is shorter, up to the day before the event."""
    begin = max(date(start.year, 1, 1), start - LOOK_BACK)
    if begin >= start:
        begin = start - LOOK_BACK
    return begin, start - timedelta(days=1)


def _inside(row: dict[str, Any], first: date, last: date) -> bool:
    if "bucket" not in row:
        return first <= datetime.fromisoformat(row["ts"]).astimezone(BRUSSELS).date() <= last
    low, high = bucket_days(row["bucket"])
    if low <= last and high >= first and not (low >= first and high <= last):
        raise ValueError("months do not fit the dates of the check; use get_data with step day")
    return first <= low and high <= last


def _average(s: Series, first: date, last: date) -> float | None:
    found = [r for r in s.rows if _inside(r, first, last)]
    if s.step == "raw":
        values = [r["value"] for r in found if r["value"] is not None]
        total, count = sum(values), len(values)
    else:
        kept = [r for r in found if r["total"] is not None]
        total, count = sum(r["total"] for r in kept), sum(r["count"] for r in kept)
    return total / count if count else None


def _before(s: Series, event: Event) -> Outcome:
    """Did the change start before the event?"""
    first, last = _window(_local(event.start).date())
    then = (_year_before(first), _year_before(last))
    now_value, then_value = _average(s, first, last), _average(s, *then)
    if now_value is None or then_value is None:
        note = (
            "Not checked whether the change started before: get_data must also cover "
            f"{then[0]} to {then[1]} and {first} to {last}."
        )
        return Outcome(numbers=[], notes=[note])
    flow = bool(s.reading and s.reading.positive_means == "export")
    if flow:
        now_value, then_value = -now_value, -then_value
    what = "net import" if flow else "average"
    unit = s.unit or "unit not given"

    def number(key: str, label: str, value: float, unit: str) -> Number:
        return Number(key=f"check:{key}", label=f"{label}, {s.name}", value=round(value, 6),
                      unit=unit, start=str(first), end=str(last))  # fmt: skip

    numbers = [
        number("average", f"Before the event, {what}", now_value, unit),
        number("year_earlier", f"Same dates a year earlier, {what}", then_value, unit),
        number("difference", f"Before the event, change in {what}", now_value - then_value, unit),
    ]
    dates = f"from {first} to {last}, before the event,"
    if then_value == 0:
        return Outcome(numbers=numbers, notes=[f"No percentage {dates} the earlier value is zero."])
    percent = 100 * (now_value - then_value) / abs(then_value)
    numbers.append(number("percent", f"Before the event, change in {what}", percent, "%"))
    if abs(percent) < SAME:
        note = f"The {what} {dates} was about the same as a year earlier."
    else:
        way = "higher" if percent > 0 else "lower"
        note = (
            f"The {what} {dates} was already {abs(percent):.0f}% {way} than a year earlier: "
            "that part of the change cannot come from the event."
        )
    return Outcome(numbers=numbers, notes=[note])


def _lost(found: list[messages.Outage], key: str, label: str, start: datetime,
          end: datetime) -> Number | None:  # fmt: skip
    """The energy these outages kept from being produced between two times."""
    mwh = sum(messages.lost_mwh(o, start, end) for o in found)
    if not mwh:
        return None
    value, unit = energy(mwh)
    return Number(key=key, label=label, value=round(value, 6), unit=unit, start=_text(start),
                  end=_text(end - timedelta(seconds=1)))  # fmt: skip


def _others(found: list[messages.Outage], start: datetime, end: datetime) -> list[Number]:
    """What else happened? Lost energy per other plant, largest first."""
    units: dict[str, list[messages.Outage]] = {}
    for outage in found:
        if messages.lost_mwh(outage, start, end):
            units.setdefault(outage.unit, []).append(outage)
    ranked = sorted(units, key=lambda u: -sum(messages.lost_mwh(o, start, end) for o in units[u]))
    numbers = []
    for unit in ranked[:OTHERS]:
        since = _text(datetime.fromisoformat(min(o.start for o in units[unit])))
        label = f"{unit}, from {since}, energy not produced in the period"
        if number := _lost(units[unit], f"other:{unit}", label, start, end):
            numbers.append(number)
    return numbers


def checks(s: Series, event: Event, rows: list[dict[str, Any]]) -> Outcome:
    """The change before the event, the other outages and the largest possible effect."""
    if len({r["split"] for r in s.rows}) > 1:
        raise ValueError("the checks need one part; filter on one, such as split_values")
    start, end = _local(event.start), _local(event.end)
    if end <= start:
        raise ValueError("the event ends before it starts")
    found = messages.outages(rows, load_readings()[("ods202", None)])
    named = set(event.message_ids)
    own = [o for o in found if o.unit in event.units or named & set(o.message_ids)]
    others = [o for o in found if o not in own]
    before = _before(s, event)
    numbers = before.numbers + _others(others, _midnight(_window(start.date())[0]), end)
    notes = [*before.notes, "Other outages of power plants in the period are listed (8 at most)."]
    plants = ", ".join(sorted({o.unit for o in own}))  # from the data, not the assistant
    label = f"Largest possible effect of the outages of {plants} (all energy not produced)"
    if largest := _lost(own, "largest_effect", label, start, end):
        numbers.append(largest)
        notes.append("The effect is at most this; other plants or imports may replace part of it.")
    else:
        notes.append("No outage matched, so no largest effect: give units or message_ids.")
    notes.append('Say "at the same time as" or "consistent with", not "because of".')
    return Outcome(numbers=numbers, notes=notes)
