"""The catalogue of datasets, read from the recorded Elia catalogue of 24 December 2026."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import Elia

from signal380 import catalogue, db, sources


@pytest.fixture
def filled(conn: sqlite3.Connection, elia: Elia, tmp_path: Path) -> sqlite3.Connection:
    catalogue.refresh(conn, fetch=elia.fetch, raw_dir=tmp_path)
    elia.asked.clear()
    return conn


def test_refresh_stores_every_dataset(conn: sqlite3.Connection, elia: Elia, tmp_path: Path) -> None:
    assert catalogue.refresh(conn, fetch=elia.fetch, raw_dir=tmp_path) == 110
    ids = {r[0] for r in conn.execute("SELECT id FROM dataset")}
    assert len(ids) == 113 and {"core:day_ahead_price", "core:gas_price_europe", "ods026"} <= ids


def test_fields_carry_unit_and_meaning(filled: sqlite3.Connection) -> None:
    flows = catalogue.load(filled, "ods026")
    assert flows is not None and flows.title == "Physical flow - by border"
    field = next(f for f in flows.fields if f.name == "physicalflowatborder")
    assert field.unit == "MW" and "Belgium is exporting" in field.meaning
    assert flows.url == "https://opendata.elia.be/explore/dataset/ods026/"


def test_a_unit_that_is_not_a_unit_is_left_out(filled: sqlite3.Connection) -> None:
    load = catalogue.load(filled, "ods001")  # Elia gives "0" as the unit of totalload
    assert load is not None
    assert {f.name: f.unit for f in load.fields}["totalload"] is None


def test_the_time_field_is_the_first_date_field(filled: sqlite3.Connection) -> None:
    fields = {i: catalogue.load(filled, i) for i in ("ods026", "ods202", "ods121")}
    assert {i: d and d.time_field for i, d in fields.items()} == {
        "ods026": "datetime",
        "ods202": "startdatetime",
        "ods121": None,
    }


def test_markup_is_removed_from_descriptions(filled: sqlite3.Connection) -> None:
    texts = [str(r[0]) for r in filled.execute("SELECT body FROM dataset")]
    assert not any(mark in t for t in texts for mark in ("<p>", "<br", "</", "&gt;", "&nbsp;"))


def test_an_unknown_dataset_is_none(filled: sqlite3.Connection) -> None:
    assert catalogue.load(filled, "ods999") is None


@pytest.mark.parametrize("failure", ["offline", "error page", "wrong shape", "empty"])
def test_a_failed_refresh_keeps_the_old_catalogue(
    filled: sqlite3.Connection, elia: Elia, tmp_path: Path, failure: str
) -> None:
    elia.failure = failure
    with pytest.raises(sources.SourceError):
        catalogue.refresh(filled, fetch=elia.fetch, raw_dir=tmp_path)
    assert filled.execute("SELECT COUNT(*) FROM dataset").fetchone()[0] == 113


def test_a_dataset_that_elia_removed_is_gone_after_a_refresh(
    filled: sqlite3.Connection, elia: Elia, tmp_path: Path
) -> None:
    old = {"id": "ods998", "source_id": "elia_od_catalogue", "body": "{}",
           "refreshed_at": "2026-01-01T00:00:00Z"}  # fmt: skip
    db.upsert(filled, "dataset", [old], ("id",))
    catalogue.refresh(filled, fetch=elia.fetch, raw_dir=tmp_path)
    assert catalogue.load(filled, "ods998") is None


def test_coverage_is_asked_once_a_day(
    filled: sqlite3.Connection, elia: Elia, tmp_path: Path
) -> None:
    def ask() -> tuple[str | None, str | None]:
        return catalogue.coverage(filled, "ods026", fetch=elia.fetch, raw_dir=tmp_path)

    assert ask() == ask() == ("2014-12-31T23:00:00Z", "2026-12-23T22:45:00Z")
    assert elia.asked == ["ods026/records"]
    db.insert(filled, "UPDATE dataset SET coverage_at = ?", ("2026-01-01T00:00:00Z",))
    ask()
    assert elia.asked == ["ods026/records"] * 2
    # a refresh of the descriptions does not forget the dates
    catalogue.refresh(filled, fetch=elia.fetch, raw_dir=tmp_path)
    loaded = catalogue.load(filled, "ods026")
    assert loaded is not None and loaded.last == "2026-12-23T22:45:00Z"


def test_old_coverage_is_used_when_the_source_does_not_answer(
    filled: sqlite3.Connection, elia: Elia, tmp_path: Path
) -> None:
    first = catalogue.coverage(filled, "ods026", fetch=elia.fetch, raw_dir=tmp_path)
    db.insert(filled, "UPDATE dataset SET coverage_at = ?", ("2026-01-01T00:00:00Z",))
    elia.failure = "offline"
    assert catalogue.coverage(filled, "ods026", fetch=elia.fetch, raw_dir=tmp_path) == first
    with pytest.raises(sources.SourceError):  # never asked before: nothing to fall back on
        catalogue.coverage(filled, "ods201", fetch=elia.fetch, raw_dir=tmp_path)


def test_a_dataset_without_dates_has_no_coverage(
    filled: sqlite3.Connection, elia: Elia, tmp_path: Path
) -> None:
    found = catalogue.coverage(filled, "ods121", fetch=elia.fetch, raw_dir=tmp_path)
    assert found == (None, None) and elia.asked == []


def test_a_new_own_dataset_shows_before_the_next_refresh(
    conn: sqlite3.Connection, elia: Elia, tmp_path: Path
) -> None:
    catalogue.refresh(conn, fetch=elia.fetch, raw_dir=tmp_path)
    conn.execute("UPDATE dataset SET refreshed_at = ?", (datetime.now(UTC).isoformat(),))
    conn.execute("DELETE FROM dataset WHERE id = 'core:gas_price_europe'")  # as before an update
    conn.commit()
    elia.asked.clear()
    catalogue.ensure(conn, fetch=elia.fetch, raw_dir=tmp_path)
    assert catalogue.load(conn, "core:gas_price_europe") is not None and elia.asked == []


def test_coverage_of_a_stored_series_comes_from_the_database(
    filled: sqlite3.Connection, elia: Elia, tmp_path: Path
) -> None:
    def ask() -> tuple[str | None, str | None]:
        return catalogue.coverage(filled, "core:load_actual", fetch=elia.fetch, raw_dir=tmp_path)

    assert ask() == (None, None)
    db.insert(filled, "INSERT INTO fetch_log (id, source_id, fetched_at, status) VALUES (?,?,?,?)",
              ("f1", "entsoe_load", "2026-12-02T00:00:00Z", "ok"))  # fmt: skip
    db.insert(
        filled,
        "INSERT INTO market_value (series, ts, resolution_min, value, unit, provisional,"
        " is_simulated, fetch_id) VALUES (?,?,?,?,?,?,?,?)",
        [("load_actual", f"2026-12-01T0{h}:00:00Z", 15, 1.0, "MW", 1, 0, "f1") for h in (1, 2)],
    )
    assert ask() == ("2026-12-01T01:00:00Z", "2026-12-01T02:00:00Z") and elia.asked == []
