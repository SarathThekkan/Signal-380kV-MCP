"""Stored results: every number has a ref that leads back to it."""

from datetime import date
from typing import Any

import pytest
from conftest import Get
from test_dataset import DECEMBER, FLOW, Y2026

from signal380 import analysis
from signal380.sources import SourceError


def numbers(result: analysis.Result) -> dict[str, analysis.StoredNumber]:
    return {n.key: n for n in result.numbers}


def of(get: Get, method: str, *ids: str, **options: Any) -> analysis.Result:
    return analysis.analyse(get.conn, method, list(ids), options)


def test_france_2026_total(get: Get) -> None:
    raw = get("ods026", FLOW, Y2026, controlarea="France")
    months = get("ods026", FLOW, Y2026, "month")
    for found, prefix in (
        (numbers(of(get, "total", raw.data_id)), ""),
        (numbers(of(get, "total", months.data_id)), "France:"),
    ):
        got = [found[prefix + k].value for k in ("import", "export", "net")]
        assert got == pytest.approx([14.64, 1.19, 13.46], abs=0.01)
        assert found[prefix + "net"].unit == "TWh" and "to Belgium" in found[prefix + "net"].label


def test_ref_points_to_one_number(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    result = of(get, "summary", chosen.data_id)
    again = of(get, "summary", chosen.data_id)
    first = result.numbers[0]
    assert again.result_id == result.result_id and first.ref == f"res:{result.result_id}:average"
    stored = analysis.number(get.conn, first.ref)
    assert stored is not None and stored.value == first.value
    assert analysis.number(get.conn, "res:00000000:average") is None


def test_spike_7_december(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    highest = numbers(of(get, "summary", chosen.data_id))["highest"]
    assert (highest.value, highest.doubtful) == (14400, 1)
    assert highest.start == "2026-12-07T16:00:00Z"  # 17:00 in Brussels


def test_unknown_method_lists_the_known_ones(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    with pytest.raises(ValueError, match="summary, total"):
        of(get, "guess", chosen.data_id)
    with pytest.raises(SourceError, match="unknown data_id"):
        of(get, "total", "dnothing")


MIX = "generatedpower"
Y2025 = (date(2025, 1, 1), date(2025, 12, 23))


def test_energy_mix(get: Get) -> None:
    for period, nuclear, gas in ((Y2025, 33, 22), (Y2026, 13, 33)):
        chosen = get("ods201", MIX, period, "month")
        found = numbers(of(get, "share_of_total", chosen.data_id))
        assert found["Nuclear:share"].value == pytest.approx(nuclear, abs=0.5)
        assert found["Fossil Gas:share"].value == pytest.approx(gas, abs=0.5)
        assert found["Nuclear:share"].unit == "%" and found["Nuclear:energy"].unit == "TWh"


def test_mix_note_names_imports(get: Get) -> None:
    chosen = get("ods201", MIX, Y2026, "month")
    notes = " ".join(of(get, "share_of_total", chosen.data_id).notes)
    assert "generation in Belgium" in notes and "imports are not included" in notes


def nemo(get: Get, period: tuple[date, date]) -> str:
    return get("ods026", FLOW, period, controlarea="UnitedKingdom").data_id


def test_nemo_usage(get: Get) -> None:
    link = {"capacity_mw": 1000, "basis": "nominal 1,000 MW"}
    for period, share in ((Y2025, 63.2), (Y2026, 60.1)):
        result = of(get, "usage_rate", nemo(get, period), **link)
        assert numbers(result)["usage"].value == pytest.approx(share, abs=0.5)
        assert any("nominal 1,000 MW" in note for note in result.notes)
    months = numbers(of(get, "usage_rate", nemo(get, Y2026), per="month", **link))
    lowest = min(months.values(), key=lambda n: n.value)
    assert lowest.key == "2026-09:usage" and lowest.value == pytest.approx(45, abs=0.5)


def test_nemo_lowest(get: Get) -> None:
    result = of(get, "lowest_periods", nemo(get, Y2026))
    found = numbers(result)
    assert (found["stretch1:hours"].value, found["stretch2:hours"].value) == (114.75, 75.5)
    assert found["stretch1:hours"].start == "2026-09-21T05:15:00Z"  # 07:15 in Brussels
    assert found["stretch2:hours"].start == "2026-10-28T08:15:00Z"  # 09:15 in Brussels
    assert "The data gives no reason for these periods." in result.notes


def test_an_unknown_option_is_refused(get: Get) -> None:
    with pytest.raises(ValueError, match="capacity"):
        of(get, "usage_rate", nemo(get, Y2026))
    with pytest.raises(ValueError, match="colour"):
        of(get, "summary", nemo(get, Y2026), colour="red")


def test_chooz_days(get: Get) -> None:
    chosen = get("ods026", FLOW, Y2026, controlarea="France")
    event = {"start": "2026-12-16T13:00", "end": "2026-12-19T13:30"}
    found = numbers(of(get, "around_event", chosen.data_id, **event))
    got = [found[f"2026-12-{day}:net_import"].value for day in range(15, 20)]
    assert got == pytest.approx([416, 737, 849, 120, 2421], abs=1)


def test_only_four_periods_reached_5000(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    result = of(get, "similar_events", chosen.data_id, level=5000)
    found = numbers(result)
    assert found["count"].value == 4
    assert all(found[f"latest{i}"].start.startswith("2026-12-07") for i in range(1, 5))
    assert any("2026-12-01 to 2026-12-23" in note for note in result.notes)


def test_two_years_are_compared_on_the_same_dates(get: Get) -> None:
    ids = [get("ods026", FLOW, p, controlarea="France").data_id for p in (Y2026, Y2025)]
    found = numbers(of(get, "compare_periods", *ids))
    assert found["later:net"].value == pytest.approx(13.46, abs=0.01)
    assert found["earlier:net"].value == pytest.approx(9.9, abs=0.05)
    assert found["net:difference"].value == pytest.approx(
        found["later:net"].value - found["earlier:net"].value, abs=0.001
    )


def test_a_result_too_large_to_read_is_refused(get: Get) -> None:
    chosen = get("ods026", FLOW, Y2026, controlarea="France").data_id
    with pytest.raises(ValueError, match=r"1071 numbers.*per month"):
        of(get, "summary", chosen, per="day")
    assert get.conn.execute("SELECT COUNT(*) FROM result").fetchone()[0] == 0
    result = of(get, "summary", chosen, per="month")
    assert len(result.model_dump_json()) // 4 < 25_000
