"""get_data: download any Elia dataset once, keep it, and select from it."""

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import Elia, recorded
from querylog import name

from signal380 import catalogue, dataset
from signal380.sources import FetchError, Raw, SourceError, record

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
FLOW, BORDER = "physicalflowatborder", "controlarea"
Y2026 = (date(2026, 1, 1), date(2026, 12, 23))
DECEMBER = (date(2026, 12, 1), date(2026, 12, 23))


class Recorded:
    """Stands in for sources.fetch with the recorded query replies; `asked` lists the requests."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, str | int]]] = []
        self.offline = False
        self.now = NOW
        self.body: bytes | None = None

    def fetch(
        self,
        source_id: str,
        params: dict[str, str | int] | None = None,
        *,
        path: str = "",
        conn: sqlite3.Connection | None = None,
        raw_dir: Path = Path("data/raw"),
    ) -> Raw:
        self.asked.append((path, params or {}))
        if self.offline:
            raise FetchError("ConnectError")
        raw = Raw(source_id=source_id, url="https://opendata.elia.be/test", status=200,
                  body=self.body or recorded(name(path, params)),
                  fetched_at=self.now.strftime("%Y-%m-%dT%H:%M:%SZ"))  # fmt: skip
        return record(conn, raw, raw_dir) if conn else raw


class Get:
    def __init__(self, conn: sqlite3.Connection, tmp_path: Path) -> None:
        self.conn, self.raw_dir, self.elia = conn, tmp_path, Recorded()

    def __call__(
        self,
        dataset_id: str,
        field: str,
        period: tuple[date, date],
        step: str = "raw",
        **filters: str,
    ) -> dataset.Selection:
        return dataset.get_data(
            self.conn, dataset_id, field, filters, *period, step,  # type: ignore[arg-type]
            fetch=self.elia.fetch, raw_dir=self.raw_dir, now=self.elia.now,
        )  # fmt: skip


@pytest.fixture
def get(conn: sqlite3.Connection, tmp_path: Path) -> Get:
    catalogue.refresh(conn, fetch=Elia().fetch, raw_dir=tmp_path)
    return Get(conn, tmp_path)


def test_a_year_of_quarter_hours_is_one_selection(get: Get) -> None:
    found = get("ods026", FLOW, Y2026, controlarea="France")
    assert (found.rows, found.missing, found.unit) == (34272, 0, "MW")
    assert len(found.preview) == 20
    rows = dataset.rows(get.conn, found.data_id)
    assert rows[0] == {"ts": "2025-12-31T23:00:00Z", "minutes": 15, "split": "France",
                       "value": rows[0]["value"], "quality": None}  # fmt: skip
    assert len(get.elia.asked) == 1


def test_monthly_energy_mix_is_small(get: Get) -> None:
    found = get("ods201", "generatedpower", Y2026, "month")
    assert found.rows == 144
    rows = dataset.rows(get.conn, found.data_id)
    assert set(rows[0]) == {"bucket", "minutes", "split", "total", "negative",
                            "count", "low", "high"}  # fmt: skip
    assert any("Hydro Pumped Storage" in note or "missing" in note for note in found.notes)


def test_monthly_flows_give_exports_and_imports_apart(get: Get) -> None:
    found = get("ods026", FLOW, Y2026, "month")
    rows = dataset.rows(get.conn, found.data_id)
    assert found.rows == 12 * 5
    assert all(r["negative"] is None or r["negative"] <= 0 for r in rows)
    assert any(r["negative"] for r in rows) and len(get.elia.asked) == 2


def test_stored_period_makes_no_request(get: Get) -> None:
    first = get("ods134", "imbalanceprice", DECEMBER)
    again = get("ods134", "imbalanceprice", (date(2026, 12, 2), date(2026, 12, 3)))
    assert len(get.elia.asked) == 1
    assert (again.rows, first.quality.keys() >= again.quality.keys()) == (192, True)


def test_recent_chunk_is_fetched_again_after_an_hour(get: Get) -> None:
    get("ods134", "imbalanceprice", DECEMBER)
    get("ods026", FLOW, (date(2025, 1, 1), date(2025, 12, 23)), controlarea="France")
    get.elia.now = NOW + timedelta(minutes=61)
    get("ods134", "imbalanceprice", DECEMBER)
    get("ods026", FLOW, (date(2025, 1, 1), date(2025, 12, 23)), controlarea="France")
    asked_2025_again = len(get.elia.asked)
    assert asked_2025_again == 3  # December twice; the closed year 2025 once


@pytest.mark.parametrize(
    ("period", "dataset_id", "field"),
    [((date(2023, 1, 1), date(2026, 1, 2)), "ods134", "imbalanceprice"),
     ((date(2024, 1, 1), date(2026, 12, 31)), "ods201", "generatedpower")],
)  # fmt: skip
def test_limits(get: Get, period: tuple[date, date], dataset_id: str, field: str) -> None:
    with pytest.raises(SourceError, match="step 'day' or 'month'"):
        get(dataset_id, field, period)
    assert not get.elia.asked


def test_21st_download_in_ten_minutes_is_refused(get: Get) -> None:
    get.elia.body = b"[]"
    for day in range(1, 21):
        get("ods134", "imbalanceprice", (date(2026, 11, day), date(2026, 11, day)))
    with pytest.raises(SourceError, match="10 minutes"):
        get("ods134", "imbalanceprice", (date(2026, 11, 21), date(2026, 11, 21)))
    assert len(get.elia.asked) == 20


@pytest.mark.parametrize(
    ("dataset_id", "field", "filters", "why"),
    [("ods134", "nonsense", {}, "unknown field"),
     ("ods134", "imbalanceprice", {"colour": "red"}, "unknown field"),
     ("ods999", "x", {}, "unknown dataset"),
     ("ods134", "qualitystatus", {}, "not a number")],
)  # fmt: skip
def test_unknown_field_or_filter_is_refused(
    get: Get, dataset_id: str, field: str, filters: dict[str, str], why: str
) -> None:
    with pytest.raises(SourceError, match=why):
        get(dataset_id, field, DECEMBER, **filters)
    assert not get.elia.asked


def test_filter_value_is_escaped(get: Get) -> None:
    get.elia.body = b"[]"
    get("ods026", FLOW, DECEMBER, controlarea="O'Brien\\")
    assert "controlarea='O\\'Brien\\\\'" in str(get.elia.asked[0][1]["where"])


def test_future_end_reports_the_last_value(get: Get) -> None:
    get.elia.body = (b'[{"datetime": "2026-12-24T10:00:00+00:00", "resolutioncode": "PT15M",'
                     b' "value": 8000.0, "given": 1, "n": 1},'
                     b' {"datetime": "2026-12-24T10:15:00+00:00", "resolutioncode": "PT15M",'
                     b' "value": null, "given": 0, "n": 1}]')  # fmt: skip
    found = get("ods001", "totalload", (date(2026, 12, 24), date(2026, 12, 31)))
    assert (found.rows, found.last_value_at) == (1, "2026-12-24T10:00:00Z")
    assert any("last value" in note.lower() for note in found.notes)
    assert found.missing == 44  # 00:00 to 10:00 Brussels has no value


def test_offline_uses_stored_rows_with_a_note(get: Get) -> None:
    get("ods134", "imbalanceprice", DECEMBER)
    get.elia.offline, get.elia.now = True, NOW + timedelta(hours=2)
    found = get("ods134", "imbalanceprice", DECEMBER)
    assert found.rows > 0 and found.fetched_at == "2026-12-25T12:00:00Z"
    assert any("2026-12-25 13:00" in note for note in found.notes)  # Brussels time
    with pytest.raises(SourceError):
        get("ods134", "imbalanceprice", (date(2026, 1, 1), date(2026, 1, 2)))


def test_an_error_page_is_an_error_not_an_empty_result(get: Get) -> None:
    get.elia.body = b'{"error_code": "ODSQLError"}'
    with pytest.raises(SourceError, match="unexpected reply"):
        get("ods134", "imbalanceprice", DECEMBER)


def test_parts_of_one_time_are_added_before_the_highest_value(get: Get) -> None:
    get.elia.body = (b'[{"datetime": "2026-12-01T00:00:00+00:00", "resolutioncode": "PT15M",'
                     b' "value": 3000.0, "given": 5, "n": 5},'
                     b' {"datetime": "2026-12-01T00:15:00+00:00", "resolutioncode": "PT15M",'
                     b' "value": 1000.0, "given": 4, "n": 5}]')  # fmt: skip
    found = get("ods031", "measured", (date(2026, 12, 1), date(2026, 12, 1)), "day")
    row: dict[str, Any] = dataset.rows(get.conn, found.data_id)[0]
    assert (row["total"], row["high"], row["low"], row["count"]) == (3000.0, 3000.0, 3000.0, 1)


def test_core_series_come_from_market_value(get: Get) -> None:
    get.conn.execute("INSERT INTO fetch_log VALUES ('f', 'entsoe_load', 't', 'ok', '', '', '', 0)")
    get.conn.executemany(
        "INSERT INTO market_value VALUES ('load_actual', ?, 60, ?, 'MW', 0, 0, ?, 'f')",
        [("2026-11-30T23:00:00Z", 9000.0, 0), ("2026-12-01T00:00:00Z", 9100.0, 0)],
    )
    found = get("core:load_actual", "value", (date(2026, 12, 1), date(2026, 12, 1)))
    assert dataset.rows(get.conn, found.data_id)[1]["value"] == 9100.0
    assert (found.rows, found.unit, get.elia.asked) == (2, "MW", [])


def test_monthly_values_have_no_length_in_minutes(get: Get) -> None:
    get.elia.body = (b'[{"datetime": "2026-09-01", "resolutioncode": "P1M", "value": 5.0,'
                     b' "given": 1, "n": 1}]')  # fmt: skip
    found = get("ods074", "congbearea_redispatchingandcountertrading",
                (date(2026, 9, 1), date(2026, 9, 30)))  # fmt: skip
    row = dataset.rows(get.conn, found.data_id)[0]
    assert (row["minutes"], row["ts"], found.missing) == (None, "2026-08-31T22:00:00Z", 0)


def test_a_finished_month_is_not_called_unfinished(get: Get) -> None:
    get.elia.body = (b'[{"bucket": "2026-07", "resolutioncode": "PT15M", "value": 10.0,'
                     b' "given": 2976, "n": 2976, "low": 0.0, "high": 1.0}]')  # fmt: skip
    found = get("ods032", "measured", (date(2026, 7, 1), date(2026, 7, 31)), "month")
    assert (found.missing, found.notes) == (0, [])


def test_a_day_without_any_value_is_not_zero_and_today_is_not_missing(get: Get) -> None:
    day = ('{"bucket": "2026-12-%s", "resolutioncode": "PT15M", "value": %s,'
           ' "given": %s, "n": 96, "low": null, "high": null}')  # fmt: skip
    days = [day % ("24", 7.0, 96), day % ("25", 1.0, 40), day % ("26", 0, 0)]
    get.elia.body = f"[{','.join(days)}]".encode()
    found = get("ods032", "measured", (date(2026, 12, 24), date(2026, 12, 26)), "day")
    assert (found.rows, found.last_value_at, found.missing) == (2, "2026-12-25", 0)
    assert any("not complete" in note for note in found.notes)
