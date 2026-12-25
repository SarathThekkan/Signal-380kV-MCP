"""Made-up series for the calculation tests."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from signal380.methods import Series
from signal380.readings import load_readings
from signal380.rules import BRUSSELS

READINGS = load_readings()
LOAD = READINGS[("ods001", "totalload")]
FLOW = READINGS[("ods026", "physicalflowatborder")]
PRICE = READINGS[("ods134", "imbalanceprice")]


def rows(first: date, days: int, value: float = 100.0, **extra: Any) -> list[dict[str, Any]]:
    """Quarter-hours of whole Brussels days."""
    moment = datetime(first.year, first.month, first.day, tzinfo=BRUSSELS).astimezone(UTC)
    last = first + timedelta(days=days)
    end = datetime(last.year, last.month, last.day, tzinfo=BRUSSELS).astimezone(UTC)
    found = []
    while moment < end:
        found.append({"ts": moment.strftime("%Y-%m-%dT%H:%M:%SZ"), "minutes": 15,
                      "split": None, "value": value, "quality": None, **extra})  # fmt: skip
        moment += timedelta(minutes=15)
    return found


def series(values: list[dict[str, Any]], reading: Any = LOAD, unit: str | None = "MW") -> Series:
    return Series(name="made up", unit=unit, reading=reading, step="raw", rows=values)
