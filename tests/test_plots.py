"""Charts from stored rows."""

from datetime import date
from typing import Any

import pytest
from series import FLOW, PRICE, READINGS, rows, series

from signal380 import plots

MIX = READINGS[("ods201", "generatedpower")]


def points(chart: dict[str, Any]) -> list[dict[str, Any]]:
    return plots.points(chart)


def day(value: float = 100.0, days: int = 1) -> list[dict[str, Any]]:
    return rows(date(2026, 1, 1), days, value=value)


def test_same_unit_shares_one_axis() -> None:
    chart = plots.spec([series(day()), series(day(50), reading=FLOW)], "line")
    assert "vconcat" not in chart and len({p["series"] for p in points(chart)}) == 2


def test_monthly_series_with_different_units_share_one_graph_as_an_index() -> None:
    def monthly(unit: str, *values: float) -> Any:
        found = [{"bucket": f"2026-0{m}", "minutes": 44640, "split": None, "total": v,
                  "negative": None, "count": 1, "low": v, "high": v}
                 for m, v in enumerate(values, start=1)]  # fmt: skip
        made = series(found, reading=PRICE, unit=unit)
        return made.model_copy(update={"step": "month"})

    chart = plots.spec([monthly("USD/MMBtu", 10, 15), monthly("EUR/MWh", 80, 40)], "line")
    assert "vconcat" not in chart
    assert chart["encoding"]["y"] == {"field": "index", "type": "quantitative",
                                      "title": "index, 2026-01 = 100"}  # fmt: skip
    assert [(p["index"], p["value"]) for p in points(chart)] == [
        (100, 10), (150, 15), (100, 80), (50, 40)]  # fmt: skip


def test_different_units_give_two_panels() -> None:
    price = series(day(), reading=PRICE, unit="EUR/MWh")
    chart = plots.spec([series(day()), price], "line")
    assert [panel["encoding"]["y"]["title"] for panel in chart["vconcat"]] == ["MW", "EUR/MWh"]


def test_every_point_is_a_row_value() -> None:
    values = day()
    for index, row in enumerate(values):
        row["value"] = index
    del values[10]
    found = [p["value"] for p in points(plots.spec([series(values)], "line"))]
    assert found[10] is None  # the gap stays a gap
    assert [v for v in found if v is not None] == [r["value"] for r in values]


def test_long_series_are_shown_per_day() -> None:
    long = series(day(days=20))
    chart = plots.spec([long], "line")
    assert len(points(chart)) == 20 and "daily average" in plots.caption([long], chart, [])


def test_caption_names_source_period_and_gaps() -> None:
    values = day()
    values[3]["value"] = None
    one = series(values)
    text = plots.caption([one], plots.spec([one], "line"), ["Elia Open Data, CC BY 4.0"])
    assert "Elia Open Data, CC BY 4.0" in text and "2026-01-01" in text
    assert "1 missing" in text and "MW" in text


def test_more_than_six_series_are_refused() -> None:
    with pytest.raises(ValueError, match="six"):
        plots.spec([series(day()) for _ in range(7)], "line")


def parts(*names: str) -> list[dict[str, Any]]:
    found = []
    for size, name in enumerate(names, start=1):
        found += [{**r, "split": name} for r in day(size * 100.0)]
    return sorted(found, key=lambda r: r["ts"])


def test_small_parts_become_other() -> None:
    fuels = series(parts("a", "b", "c", "d", "e", "f", "g"), reading=MIX)
    named = {p["series"] for p in points(plots.spec([fuels], "line"))}
    assert named == {"c", "d", "e", "f", "g", "Other"}


def test_share_chart_shows_percentages() -> None:
    fuels = series(parts("Gas", "Nuclear"), reading=MIX)
    chart = plots.spec([fuels], "share")
    assert [round(p["value"]) for p in points(chart)] == [67, 33]
    assert "imports are not included" in plots.caption([fuels], chart, [])


def test_legend_names_are_short() -> None:
    france = series([{**r, "split": "France"} for r in day()], reading=FLOW)
    france.name = "ods026 physicalflowatborder France"
    assert {p["series"] for p in points(plots.spec([france], "line"))} == {"France"}
    price = series(day(), reading=PRICE, unit="EUR/MWh")
    price.name = "ods134 imbalanceprice"
    assert {p["series"] for p in points(plots.spec([price], "line"))} == {"imbalanceprice"}
    years = [series(parts("Gas", "Nuclear"), reading=MIX) for _ in range(2)]
    years[1].rows = [{**r, "ts": "2025" + r["ts"][4:]} for r in years[1].rows]
    found = {p["series"] for p in points(plots.spec(years, "share"))}
    assert all(name[0] == "2" for name in found) and len(found) == 2
