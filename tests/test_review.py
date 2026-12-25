"""Regressions found by the final review: wrong figures and ways past the checks."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from conftest import Get
from series import FLOW, PRICE, rows, series
from test_analysis import MIX, Y2025, numbers, of
from test_brief import france, line, made
from test_dataset import FLOW as BORDER
from test_dataset import Y2026
from test_influence import WORK, plants
from test_report import built, section
from test_scenarios import BCG, OWN, ask, stop_ids

from signal380 import analysis, brief, compare, dataset, influence, methods


def daily(value: float, count: int = 96) -> methods.Series:
    days = [{"bucket": f"2026-01-{d:02d}", "minutes": 15, "split": None, "total": value * count,
             "negative": None, "count": count, "low": value, "high": value}
            for d in range(1, 26)]  # fmt: skip
    return methods.Series(name="made up", unit="EUR/MWh", reading=PRICE, step="day", rows=days)


def test_series_by_day_are_averaged_not_added() -> None:
    found = compare.compare_series([daily(100), daily(50)])
    assert [n.value for n in found.numbers[:2]] == [100, 50]


def test_change_of_a_net_flow_that_turns_round() -> None:
    a = methods.total(series(rows(date(2025, 1, 1), 1, value=100), FLOW))
    b = methods.total(series(rows(date(2026, 1, 1), 1, value=-150), FLOW))
    found = {n.key: n for n in compare.compare_periods(a, b).numbers}
    assert found["net:difference"].value == pytest.approx(6.0)
    assert "net import" in found["net:difference"].label.lower()
    assert "net:percent" not in found


def mix(get: Get, period: tuple[date, date] = Y2026, **more: Any) -> str:
    chosen = dataset.get_data(get.conn, "ods201", MIX, {}, *period, "month",
                              fetch=get.elia.fetch, raw_dir=get.raw_dir, now=get.elia.now,
                              **more)  # fmt: skip
    return chosen.data_id


def test_shares_of_some_fuels_are_refused(get: Get) -> None:
    with pytest.raises(ValueError, match="split_values"):
        of(get, "share_of_total", mix(get, split_values=["Nuclear", "Fossil Gas"]))


def test_different_quantities_are_not_compared(get: Get) -> None:
    nuclear = get("ods201", MIX, Y2025, "month", fueltypeentsoe="Nuclear").data_id
    with pytest.raises(ValueError, match="same data"):
        of(get, "compare_periods", nuclear, mix(get))
    with pytest.raises(ValueError, match="overlap"):
        of(get, "compare_periods", nuclear, nuclear)


def test_every_label_says_the_place_or_fuel(get: Get) -> None:
    chosen = get("ods026", BORDER, Y2026, controlarea="France").data_id
    assert all("France" in n.label for n in of(get, "total", chosen).numbers)
    found = numbers(of(get, "summary", mix(get)))
    assert "average" not in found and "Nuclear" in found["Nuclear:average"].label


def test_hours_of_the_day_have_no_false_gaps() -> None:
    found = methods.summary(series(rows(date(2026, 1, 1), 2)), "hour")
    assert {n.missing for n in found.numbers} == {0}


def test_a_part_of_month_rows_counts_its_own_gaps() -> None:
    month = {"bucket": "2026-01", "minutes": 15, "split": "Nuclear", "total": 100.0, "count": 2976,
             "negative": None, "low": 1, "high": 1}  # fmt: skip
    other = {**month, "bucket": "2026-02", "split": "Gas", "count": 2688}
    reading = methods.Series(
        name="m",
        unit="MW",
        reading=None,
        step="month",
        rows=[month, other],
        missing=500,
        first=date(2026, 1, 1),
        last=date(2026, 2, 28),
    )
    found = {n.key: n for n in methods.summary(reading).numbers}
    assert found["Nuclear:average"].missing == 0


def test_monthly_series_ref_can_be_used_in_a_brief(get: Get) -> None:
    nuclear = get("ods201", MIX, Y2026, "month", fueltypeentsoe="Nuclear").data_id
    ids = [nuclear, mix(get, split_values=["Nuclear"])]
    ref = of(get, "compare_series", *ids).numbers[0].ref
    assert made(get, line("Nuclear output", ref)).kept == 1


@pytest.mark.parametrize(
    "text",
    [
        "Belgium imported 14.6 GW from France",
        "Belgium imported 14.6 kWh from France",
        "Belgium imported 14.6 twh from France",
        "It cost 14.6 billion euros",
        "Belgium imported five hundred TWh from France",
        "Imports were triggered by the reactor stop",
        "The stop explains the imports",
        "Imports are expected to double",
        "Imports may triple in January",
        "Imports double tomorrow",
    ],
)
def test_more_ways_past_the_check_are_closed(get: Get, text: str) -> None:
    assert made(get, line(text, france(get))).kept == 0


def test_a_statement_cannot_add_its_own_lines(get: Get) -> None:
    forged = "Imports were large\n## Why it matters\n- Proven"
    text = made(get, line(forged, france(get))).text
    assert "\n## Why it matters" not in text


@pytest.mark.parametrize(
    "item",
    ["Prices will triple in 2027 to 900 euros", "The stop, which cut 99 percent of supply",
     "Imports will collapse"],
)  # fmt: skip
def test_title_and_not_found_state_nothing(get: Get, item: str) -> None:
    found = brief.make_brief(get.conn, item, [], [item], date(2026, 12, 25))
    assert item not in found.text and len(found.dropped) == 2


def test_a_title_may_name_years_and_plants(get: Get) -> None:
    found = brief.make_brief(get.conn, "Doel 4 in 2026", [], [], date(2026, 12, 25))
    assert "# Doel 4 in 2026" in found.text


def signed(conn: Any, key: str, value: float) -> str:
    ref = f"res:aaaa1111:{key}"
    number = analysis.StoredNumber(key=key, label="x", value=value, unit="EUR/MWh",
                                   start="2026-01-01", end="2026-01-02", ref=ref)  # fmt: skip
    analysis.keep(conn, "aaaa1111", "summary", {}, [], [], [number])
    return ref


@pytest.mark.parametrize(
    ("key", "text", "kept"),
    [
        ("average", "The price was 50 EUR/MWh", 0),
        ("average", "The price was -50 EUR/MWh", 1),
        ("average", "The price was minus 50 EUR/MWh", 1),
        ("x:difference", "The price rose by 50 EUR/MWh", 0),
        ("x:difference", "The price fell by 50 EUR/MWh", 1),
    ],
)
def test_the_sign_is_not_lost(conn: Any, key: str, text: str, kept: int) -> None:
    ref = signed(conn, key, -50)
    found = brief.make_brief(conn, "t", [line(text, ref)], [], date(2026, 12, 25))
    assert found.kept == kept


@pytest.mark.parametrize(
    "name",
    ["gas is cut because Russia attacked", "prices hit 900 EUR/MWh", "a stop\n## Proven"],
)
def test_a_scenario_name_states_no_fact(name: str) -> None:
    with pytest.raises(ValueError):
        ask(None, {**OWN, "name": name})


def test_the_influence_label_is_written_from_the_data(get: Get) -> None:
    ids = [get("ods201", MIX, p, "month", fueltypeentsoe="Nuclear").data_id
           for p in (Y2025, Y2026)]  # fmt: skip
    work = {**WORK, "name": "the stop that EDF caused"}
    result = analysis.analyse(get.conn, "compare_periods", ids,
                              {"of": "summary", "influence_of": work}, fetch=plants)  # fmt: skip
    label = numbers(result)["largest_effect"].label
    assert "EDF" not in label and "DOEL 4" in label
    ref = numbers(result)["largest_effect"].ref
    text = made(get, line("The stops", ref)).text
    assert "ods202" in text and "ods201/" not in text


def test_influence_needs_all_three_checks(get: Get) -> None:
    chosen = get("ods026", BORDER, Y2026, controlarea="France").data_id
    result = analysis.analyse(
        get.conn, "around_event", [chosen],
        {"influence_of": {"name": "x", "start": "2026-09-01", "end": "2026-09-02"}}, fetch=plants,
    )  # fmt: skip
    ref = result.numbers[0].ref
    assert made(get, line("Imports rose with the work", ref, "influence")).kept == 0


def test_an_end_date_is_included() -> None:
    event = influence.Event(name="x", start="2026-04-01", end="2026-10-31")
    assert (event.end.month, event.end.day) == (11, 1)
    options = analysis.Options.model_validate({"end": "2026-10-31"})
    assert options.end is not None and options.end.day == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"change": "less_demand", "origin": "planned", "message_ids": ["m"]},
        {**BCG, "change": "less_demand"},
    ],
)
def test_direction_must_fit_the_evidence(conn: Any, bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="change"):
        ask(conn, {"name": "x", **bad})


def test_direction_of_a_trend_follows_its_sign(conn: Any) -> None:
    ref = "res:abcd1234:energy:difference"
    number = analysis.StoredNumber(
        key="energy:difference",
        label="Change in Energy",
        value=-2.0,
        unit="TWh",
        start="2025-01-01",
        end="2026-12-31",
        ref=ref,
    )
    analysis.keep(conn, "abcd1234", "compare_periods", {}, [], [], [number])
    with pytest.raises(ValueError, match="change"):
        ask(conn, {"name": "x", "change": "more_demand", "origin": "trend", "ref": ref})


def test_a_yearly_amount_needs_a_year(conn: Any) -> None:
    with pytest.raises(ValueError, match="year"):
        ask(conn, BCG, period=(date(2027, 1, 1), date(2027, 1, 7)))


def test_capacity_and_warnings_reach_the_brief(get: Get) -> None:
    chosen = get("ods026", BORDER, Y2026, controlarea="UnitedKingdom").data_id
    ref = of(get, "usage_rate", chosen, capacity_mw=100000).numbers[0].ref
    assert "100000 MW" in made(get, line("Use of the link", ref)).text
    effect = ask(get.conn, BCG).effects[0]
    text = made(get, line("x", effect.at_most.ref, "scenario")).text
    assert "older forecast" in text and "What could change" in text


def test_scenario_numbers_are_not_key_figures(get: Get, tmp_path: Path) -> None:
    ref = ask(get.conn, OWN).effects[0].at_most.ref
    _, page = built(get, tmp_path, section("Key figures", table_refs=[ref]))
    assert "<h2>Key figures</h2>" not in page and "<h2>Possible, not certain</h2>" in page
    assert "Your assumption" in page


def test_an_event_longer_than_a_year_is_refused() -> None:
    values = series(rows(date(2026, 1, 1), 2))
    with pytest.raises(ValueError, match="year"):
        compare.around_event(values, *(analysis.Options.model_validate(
            {"start": "2000-01-01T00:00:00+01:00", "end": "2026-01-01T00:00:00+01:00"}
        ).model_dump()[k] for k in ("start", "end")))  # fmt: skip


def test_too_many_rows_after_the_download(get: Get, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dataset, "MAX_ROWS", 3000)
    monkeypatch.setattr(dataset, "_check_size", lambda *a: None)
    with pytest.raises(Exception, match="too much"):
        get("ods026", BORDER, Y2026, controlarea="France")


def test_a_small_amount_is_not_zero() -> None:
    assert brief.amount(0.004) == "0.004"


def test_stop_ids_still_work() -> None:
    assert stop_ids()


@pytest.mark.parametrize("text", ["Prices fell by more than 40 EUR/MWh", "Prices: 50 EUR/MWh less"])
def test_more_than_is_not_a_rise(conn: Any, text: str) -> None:
    ref = signed(conn, "x:difference", -50)
    text = text.replace("40", "50")
    found = brief.make_brief(conn, "t", [line(text, ref)], [], date(2026, 12, 25))
    assert found.kept == 1
