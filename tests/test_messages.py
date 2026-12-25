"""Outages from message datasets: only the latest version that is still active counts."""

import json
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from conftest import recorded

from signal380 import messages
from signal380.readings import load_readings
from signal380.rules import BRUSSELS

PLANTS = load_readings()[("ods202", None)]
GRID = load_readings()[("ods203", None)]
ROWS: list[dict[str, Any]] = json.loads(recorded("ods202_nuclear"))


def year(number: int) -> list[dict[str, Any]]:
    first, after = str(number), str(number + 1)
    return [r for r in ROWS if r["startoutagetstime"] < after and r["endoutagetstime"] > first]


def day(stamp: str) -> str:
    return datetime.fromisoformat(stamp).astimezone(BRUSSELS).date().isoformat()


def full(rows: list[dict[str, Any]], unit: str, number: int) -> list[tuple[str, str]]:
    return [
        (day(o.start), day(o.end))
        for o in messages.outages(rows, PLANTS)
        if o.unit == unit and o.available_mw == 0 and day(o.end) >= f"{number}-01-01"
        and day(o.start) <= f"{number}-12-31"
    ]  # fmt: skip


def test_1457_rows_are_21_messages() -> None:
    rows = year(2026)
    assert len(rows) >= 1457 and len({r["mrid"] for r in rows}) >= 21


def row(version: int, status: str, message: str = "m") -> dict[str, Any]:
    return {"mrid": message, "version": version, "outagestatus": status, "type": "Planned",
            "productionunitname": "X", "technicalpmax": 1000, "availablepowerduringoutage": 0,
            "outagereason": "work", "lastupdated": "2026-01-01T00:00:00+00:00",
            "startoutagetstime": "2026-03-01T00:00:00+00:00",
            "endoutagetstime": "2026-03-02T00:00:00+00:00"}  # fmt: skip


def test_a_message_cancelled_later_is_gone() -> None:
    assert messages.outages([row(1, "Active"), row(2, "Dismissed")], PLANTS) == []
    mixed = [row(3, "Active"), row(3, "Dismissed"), row(2, "Active")]
    assert len(messages.current(mixed, PLANTS)) == 1


def test_ramp_rows_do_not_become_separate_outages() -> None:
    message, count = Counter((r["mrid"], r["version"]) for r in ROWS).most_common(1)[0]
    mine = [r for r in ROWS if r["mrid"] == message[0]]
    assert count >= 90
    assert len(messages.outages(mine, PLANTS)) <= 1


def test_doel_4_was_out_twice_in_2026() -> None:
    assert full(ROWS, "DOEL 4", 2026) == [("2026-04-01", "2026-10-20"),
                                          ("2026-10-24", "2026-10-31")]  # fmt: skip


def test_planned_2027() -> None:
    assert full(ROWS, "DOEL 4", 2027) == [("2027-04-01", "2027-10-31")]
    assert full(ROWS, "TIHANGE 3", 2027) == [("2027-04-03", "2027-11-01")]


def test_closed_unit_is_kept_apart() -> None:
    closed = [o for o in messages.outages(ROWS, PLANTS) if o.unit == "DOEL 2"][-1]
    assert closed.end.startswith("2099") and "shutdown" in closed.reason.lower()


def test_lost_energy_counts_each_period_once() -> None:
    half = {**row(1, "Active", "n"), "availablepowerduringoutage": 600,
            "startoutagetstime": "2026-03-02T00:00:00+00:00",
            "endoutagetstime": "2026-03-02T10:00:00+00:00"}  # fmt: skip
    over = {**half, "mrid": "o", "availablepowerduringoutage": 1100}
    found = messages.outages([row(1, "Active"), row(1, "Active", "twin"), half, over], PLANTS)
    start, end = datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 3, tzinfo=UTC)
    assert sum(messages.lost_mwh(o, start, end) for o in found) == 24 * 1000 + 10 * 400
    assert messages.above_maximum([over, half]) == 1


def grid(status: str, message: str = "", version: int | None = None) -> dict[str, Any]:
    times = {"startdatetime": "2026-03-01", "enddatetime": "2026-03-02"}
    who = {"id": message or None, "version": version, "assetname": "line A"}
    return {**who, **times, "outagestatus": status}


def test_grid_rows_without_an_id_are_matched_by_asset_and_times() -> None:
    assert len(messages.current([grid("Active"), grid("Active")], GRID)) == 1
    assert messages.current([grid("Active"), grid("Cancelled")], GRID) == []
    newer = [grid("Active", "a", 1), grid("Cancelled", "a", 2)]
    assert messages.current(newer, GRID) == []


def test_a_reduction_during_a_full_outage_adds_nothing() -> None:
    part = {**row(1, "Active", "p"), "availablepowerduringoutage": 600}
    found = messages.outages([row(1, "Active"), part], PLANTS)
    start, end = datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 3, tzinfo=UTC)
    assert [sum(messages.lost_mwh(o, start, end) for o in found), len(found)] == [24 * 1000, 1]


def test_a_ramp_that_ends_where_the_outage_starts_belongs_to_it() -> None:
    reduced = [
        o for o in messages.outages(ROWS, PLANTS)
        if o.unit == "DOEL 4" and o.available_mw > 0 and o.start.startswith("2026")
    ]  # fmt: skip
    assert reduced == []
