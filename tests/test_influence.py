"""The three checks of a question on how one thing influenced another."""

import json
from datetime import date, datetime
from typing import Any

import pytest
from conftest import Get, recorded
from series import rows, series
from test_analysis import MIX, Y2025, Y2026, numbers

from signal380 import analysis, influence
from signal380.rules import BRUSSELS
from signal380.sources import Raw


def plants(source_id: str, params: Any = None, *, path: str = "", **io: Any) -> Raw:
    assert path == "ods202/exports/json"
    return Raw(source_id=source_id, url="", body=recorded("ods202_nuclear"), status=200,
               fetched_at="2026-12-25T00:00:00Z")  # fmt: skip


WORK = {"name": "nuclear maintenance", "start": "2026-04-01", "end": "2026-10-31",
        "units": ["DOEL 4", "TIHANGE 3"]}  # fmt: skip


def nuclear(get: Get) -> analysis.Result:
    ids = [
        get("ods201", MIX, period, "month", fueltypeentsoe="Nuclear").data_id
        for period in (Y2025, Y2026)
    ]
    return analysis.analyse(
        get.conn, "compare_periods", ids, {"of": "summary", "influence_of": WORK}, fetch=plants
    )


def test_nuclear_was_lower_before_the_maintenance(get: Get) -> None:
    result = nuclear(get)
    assert numbers(result)["before:percent"].value == pytest.approx(-42, abs=0.5)
    assert any("before" in note for note in result.notes)


def test_other_closures_are_listed(get: Get) -> None:
    found = numbers(nuclear(get))
    assert "from 2025-12-01" in found["other:DOEL 2"].label
    assert "other:DOEL 4" not in found
    assert found["largest_effect"].unit == "TWh"


def outage(unit: str, mrid: str, start: str, end: str) -> dict[str, Any]:
    return {"mrid": mrid, "version": 1, "outagestatus": "Active", "type": "Planned",
            "productionunitname": unit, "technicalpmax": 1000, "availablepowerduringoutage": 0,
            "outagereason": "work", "lastupdated": "2026-01-01T00:00:00+00:00",
            "startoutagetstime": start, "endoutagetstime": end}  # fmt: skip


def test_largest_effect_is_capacity_times_hours() -> None:
    one = outage("X", "m1", "2026-03-01T00:00:00+00:00", "2026-03-02T00:00:00+00:00")
    event = influence.Event(
        name="X stop",
        start=datetime(2026, 2, 1, tzinfo=BRUSSELS),
        end=datetime(2026, 4, 1, tzinfo=BRUSSELS),
        message_ids=["m1"],
    )
    values = series(rows(date(2025, 1, 1), 31) + rows(date(2026, 1, 1), 31))
    found = influence.checks(values, event, [one])
    largest = next(n for n in found.numbers if n.key == "largest_effect")
    assert (largest.value, largest.unit) == (24, "GWh")


def test_missing_earlier_year_is_said() -> None:
    event = influence.Event(name="x", start="2026-02-01", end="2026-02-02")
    found = influence.checks(series(rows(date(2026, 1, 1), 31)), event, [])
    assert any("2025-01-01 to 2025-01-31" in note for note in found.notes)
    assert not any(n.key.startswith("before") for n in found.numbers)


def test_influence_needs_a_comparing_method(get: Get) -> None:
    chosen = get("ods201", MIX, Y2026, "month", fueltypeentsoe="Nuclear")
    with pytest.raises(ValueError, match="influence_of"):
        analysis.analyse(get.conn, "summary", [chosen.data_id], {"influence_of": WORK})


def test_fixture_has_the_units() -> None:
    assert "DOEL 2" in {r["productionunitname"] for r in json.loads(recorded("ods202_nuclear"))}
