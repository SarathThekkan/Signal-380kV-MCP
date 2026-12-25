"""Comparing periods, events and series."""

from datetime import date, datetime
from typing import Any

import pytest
from series import FLOW, PRICE, rows, series

from signal380 import compare, methods
from signal380.rules import BRUSSELS


def value(outcome: methods.Outcome, key: str) -> float:
    return next(n.value for n in outcome.numbers if n.key == key)


def at(month: int, day: int, hour: int = 0) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=BRUSSELS)


def test_difference_is_later_minus_earlier_in_one_unit() -> None:
    a = methods.total(series(rows(date(2025, 1, 1), 2, value=100)))
    b = methods.total(series(rows(date(2026, 1, 1), 2, value=150)))
    for found in (compare.compare_periods(a, b), compare.compare_periods(b, a)):
        assert value(found, "energy:difference") == pytest.approx(2.4)
        assert value(found, "energy:percent") == 50


def test_unequal_periods_are_refused() -> None:
    a = methods.total(series(rows(date(2025, 1, 1), 365)))
    b = methods.total(series(rows(date(2026, 1, 1), 357)))
    with pytest.raises(ValueError, match="2025-01-01 to 2025-12-23"):
        compare.compare_periods(a, b)


def test_percent_of_zero_is_left_out() -> None:
    a = methods.total(series(rows(date(2025, 1, 1), 1, value=0)))
    b = methods.total(series(rows(date(2026, 1, 1), 1)))
    found = compare.compare_periods(a, b)
    assert [n.key for n in found.numbers] == ["energy:difference"]
    assert any("zero" in note for note in found.notes)


def weeks(during: float) -> list[dict[str, Any]]:
    values = rows(date(2026, 11, 1), 30, value=100)
    for row in values:
        if "2026-11-29T23:00:00Z" <= row["ts"] < "2026-11-30T23:00:00Z":
            row["value"] = during
    return values


@pytest.mark.parametrize(("during", "word"), [(100, "inside"), (500, "outside")])
def test_event_is_compared_with_four_weeks_before(during: float, word: str) -> None:
    found = compare.around_event(series(weeks(during)), at(11, 30), at(12, 1))
    assert value(found, "during:average") == during and value(found, "normal:highest") == 100
    assert any(word in note for note in found.notes)


def test_missing_earlier_weeks_are_said() -> None:
    found = compare.around_event(series(rows(date(2026, 11, 20), 12)), at(11, 30), at(12, 1))
    assert any("1 of 4" in note for note in found.notes)


def test_similar_events_name_the_searched_period() -> None:
    values = rows(date(2026, 12, 1), 3, value=50)
    values[5]["value"], values[200]["value"] = 6000, 9000
    found = compare.similar_events(series(values, reading=PRICE, unit="EUR/MWh"), 5000)
    assert (value(found, "count"), value(found, "largest"), value(found, "latest1")) == (
        2, 9000, 9000,
    )  # fmt: skip
    assert any("2026-12-01 to 2026-12-03" in note for note in found.notes)


def test_correlation_needs_20_shared_points() -> None:
    values = rows(date(2026, 1, 1), 1)
    for index, row in enumerate(values):
        row["value"] = index
    price = series(values, reading=PRICE, unit="EUR/MWh")
    found = compare.compare_series([series(values), price])
    assert value(found, "correlation") == pytest.approx(1)
    assert "This does not show a cause." in found.notes
    short = compare.compare_series([series(values[:19]), series(values[:19])])
    assert not any(n.key == "correlation" for n in short.numbers)


def test_series_without_unit_is_not_combined() -> None:
    values = rows(date(2026, 1, 1), 1)
    with pytest.raises(ValueError, match="unit"):
        compare.compare_series([series(values), series(values, reading=None, unit=None)])


def test_flows_around_an_event_are_net_import() -> None:
    values = rows(date(2026, 11, 29), 3, value=-400)
    found = compare.around_event(series(values, reading=FLOW), at(11, 30), at(12, 1))
    assert value(found, "2026-11-30:net_import") == 400
