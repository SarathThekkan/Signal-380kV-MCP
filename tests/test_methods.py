"""Calculations: pure functions on rows."""

from datetime import date

import pytest
from series import FLOW, PRICE, rows, series

from signal380 import methods


def value(outcome: methods.Outcome, key: str) -> float:
    return next(n.value for n in outcome.numbers if n.key == key)


@pytest.mark.parametrize(("day", "mwh"), [(date(2026, 3, 29), 2300), (date(2026, 10, 25), 2500)])
def test_day_of_23_and_25_hours(day: date, mwh: float) -> None:
    found = methods.total(series(rows(day, 1)))
    assert (found.numbers[0].unit, value(found, "energy")) == ("GWh", mwh / 1000)


def test_a_gap_is_not_zero() -> None:
    values = rows(date(2026, 1, 1), 1)
    values[10]["value"] = None
    del values[20]
    found = methods.summary(series(values))
    assert (value(found, "average"), found.numbers[0].missing) == (100, 2)


def test_adding_power_values_is_refused() -> None:
    found = methods.summary(series(rows(date(2026, 1, 1), 1)))
    assert [n.key for n in found.numbers] == ["average", "lowest", "highest"]


def test_total_without_a_reading_is_refused() -> None:
    with pytest.raises(ValueError, match="not checked yet"):
        methods.total(series(rows(date(2026, 1, 1), 1), reading=None))
    with pytest.raises(ValueError, match="not added up"):
        methods.total(series(rows(date(2026, 1, 1), 1), reading=PRICE))


def test_flows_give_import_export_and_net_with_the_direction_in_words() -> None:
    values = rows(date(2026, 1, 1), 1, value=-200) + rows(date(2026, 1, 2), 1, value=50)
    found = methods.total(series(values, reading=FLOW))
    assert [value(found, k) for k in ("import", "export", "net")] == [4.8, 1.2, 3.6]
    assert "to Belgium" in found.numbers[2].label


def test_doubtful_values_are_counted() -> None:
    values = rows(date(2026, 1, 1), 1)
    values[0].update(value=900, quality="DataIssue")
    found = methods.summary(series(values, reading=PRICE))
    assert [n.doubtful for n in found.numbers] == [1, 0, 1]  # average, lowest, highest


def test_summary_per_day_and_per_hour_of_the_day() -> None:
    values = rows(date(2026, 1, 1), 2)
    days = methods.summary(series(values), "day")
    assert value(days, "2026-01-02:average") == 100 and len(days.numbers) == 6
    hours = methods.summary(series(values), "hour")
    assert value(hours, "00:average") == 100 and len(hours.numbers) == 72


def test_a_gap_ends_a_stretch() -> None:
    values = rows(date(2026, 1, 1), 1, value=0)
    values[8]["value"] = None
    found = methods.lowest_periods(series(values, reading=FLOW))
    lengths = [n.value for n in found.numbers if n.key.startswith("stretch")]
    assert lengths == [21.75, 2.0]
