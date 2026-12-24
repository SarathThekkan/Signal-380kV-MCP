"""Charts drawn by code from tool rows."""

from datetime import datetime, timedelta
from typing import Any

import pytest

from signal380 import charts
from signal380.settings import UserSettings

T0 = datetime.fromisoformat("2026-08-14T22:00:00Z")  # 15 Aug 00:00 in Brussels


def iso(i: int) -> str:
    return (T0 + i * timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(i: int, value: float, series: str = "imbalance_price", **over: Any) -> dict[str, Any]:
    return {
        "ref": f"mv:{series}:{iso(i)}:f1", "series": series, "ts": iso(i), "value": value,
        "unit": "EUR/MWh" if series == "imbalance_price" else "MW", "provisional": False,
        "is_simulated": False, "source_id": "elia_od_imbalance",
        "fetched_at": "2026-08-16T08:00:00Z", **over,
    }  # fmt: skip


HISTORY = [row(i - 20, 100.0) for i in range(20)]
ROWS = [row(0, 120.0), row(1, 900.0), row(2, 90.0, provisional=True), row(4, 110.0)]  # 3 is missing
EVENTS = [{"ref": "ev:x", "ts": iso(1), "end_ts": iso(1), "value": 900.0}]


def price_data() -> list[dict[str, Any]]:
    spec = charts.spec("price", ROWS, events=EVENTS, history=HISTORY)
    data: list[dict[str, Any]] = spec["data"]["values"]
    return data


def test_c3_every_plotted_value_equals_its_tool_row_and_gaps_stay_gaps() -> None:
    data = price_data()
    assert [d["value"] for d in data] == [120.0, 900.0, 90.0, None, 110.0]
    assert [d["t"] for d in data][:2] == ["15 Aug 00:00 CEST", "15 Aug 00:15 CEST"]


def test_c1_the_spike_is_marked_provisional_shaded_and_the_normal_range_drawn() -> None:
    data = price_data()
    assert [d["event"] for d in data] == [None, 900.0, None, None, None]
    assert [d["provisional"] for d in data] == [False, False, True, False, False]
    assert (data[0]["low"], data[0]["high"]) == (-200.0, 400.0)  # median 100, floor 300
    marks = [layer["mark"]["type"] for layer in charts.spec("price", ROWS)["layer"]]
    assert marks == ["rect", "area", "line", "point"]


def test_the_band_follows_the_readers_settings_and_needs_history() -> None:
    reader = UserSettings.model_validate({"price_spike.floor": 50})
    with_history = charts.spec("price", ROWS, history=HISTORY, reader=reader)
    assert with_history["data"]["values"][0]["high"] == 150.0
    assert charts.spec("price", ROWS)["data"]["values"][0]["high"] is None


def test_volumes_are_bars_and_grid_sits_below_price_on_one_time_axis() -> None:
    volumes = [row(0, 5.0, "afrr_up"), row(0, 7.0, "afrr_down")]
    bars = charts.spec("volumes", volumes)
    assert bars["mark"]["type"] == "bar"
    assert sorted(d["value"] for d in bars["data"]["values"]) == [5.0, 7.0]
    grid = [row(i, 10.0 * i, "system_imbalance") for i in (0, 1)]
    both = charts.spec("price_grid", [*ROWS, *grid])
    top, bottom = both["vconcat"]
    assert (
        top["layer"][0]["encoding"]["x"]["scale"]["domain"]
        == bottom["encoding"]["x"]["scale"]["domain"]
    )


@pytest.mark.parametrize(("kind", "rows"), [("pie", ROWS), ("price", []),
                         ("price", [*ROWS, row(0, 1.0, "afrr_up")])])  # fmt: skip
def test_an_unknown_kind_no_rows_or_mixed_series_is_refused(
    kind: str, rows: list[dict[str, Any]]
) -> None:
    with pytest.raises(ValueError):
        charts.spec(kind, rows)


def test_the_clock_change_day_has_no_two_points_on_one_label() -> None:
    start = datetime.fromisoformat("2026-10-25T00:00:00Z")  # 02:00 CEST, then 02:00 CET
    rows = [row(0, 1.0, ts=(start + i * timedelta(minutes=15)).isoformat()) for i in range(8)]
    labels = [d["t"] for d in charts.spec("price", rows)["data"]["values"]]
    assert len(set(labels)) == 8


def test_the_caption_has_series_unit_period_fetch_time_and_labels() -> None:
    text = charts.caption(ROWS)
    for part in (
        "imbalance_price", "EUR/MWh", "2026-08-15 00:00 to 2026-08-15 01:00 CEST",
        "fetched 2026-08-16 10:00 CEST", "provisional", "min 90.0", "max 900.0", "1 missing",
    ):  # fmt: skip
        assert part in text


def test_png_draws_the_chart_with_a_broken_line_at_the_gap() -> None:
    spec = charts.spec("price", ROWS, events=EVENTS, history=HISTORY)
    assert charts.png(spec).startswith(b"\x89PNG")
    svg = charts.svg(spec)
    line = svg.split('class="mark-line', 1)[1].split("</g>", 1)[0]
    path = line.split(' d="', 1)[1].split('"', 1)[0]
    assert path.count("M") == 2  # two separate strokes


def test_a_point_inside_the_normal_range_is_not_marked_even_within_an_event() -> None:
    """Events are detected at the most sensitive thresholds, so they can start and end with
    periods that are inside this reader's normal range."""
    wide = [{**EVENTS[0], "ts": iso(0), "end_ts": iso(2)}]
    spec = charts.spec("price", ROWS, events=wide, history=HISTORY)
    assert [d["event"] for d in spec["data"]["values"]][:3] == [None, 900.0, None]
