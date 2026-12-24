"""The Elia collector stores prices and volumes from recorded real replies."""

import json
import sqlite3
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from conftest import FETCHED_AT, fake_fetch, load

from signal380 import collect, db
from signal380.sources import load_register


def test_run_stores_rows_with_utc_time_unit_and_provisional_flag(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    res = collect.run("elia_od_imbalance", conn, fetch=fake_fetch(elia_body), raw_dir=tmp_path)
    assert (res.status, res.rows) == ("ok", 8)
    row = conn.execute(
        "SELECT value, unit, resolution_min, provisional, is_simulated FROM market_value"
        " WHERE series = ? AND ts = ?",
        ("imbalance_price", "2026-11-29T22:45:00Z"),
    ).fetchone()
    assert tuple(row) == (232.89, "EUR/MWh", 15, 1, 0)


def test_fetch_log_keeps_time_fingerprint_and_raw_file(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    res = collect.run("elia_od_imbalance", conn, fetch=fake_fetch(elia_body), raw_dir=tmp_path)
    log = conn.execute("SELECT * FROM fetch_log WHERE id = ?", (res.fetch_id,)).fetchone()
    assert log["fetched_at"] == FETCHED_AT and log["status"] == "ok"
    assert len(log["fingerprint"]) == 64
    assert Path(log["file_path"]).read_bytes() == elia_body


def test_validated_values_are_not_provisional(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    data = json.loads(elia_body)
    data["results"][0]["qualitystatus"] = "Validated"
    collect.run(
        "elia_od_imbalance", conn, fetch=fake_fetch(json.dumps(data).encode()), raw_dir=tmp_path
    )
    flags = {
        r["ts"]: r["provisional"] for r in conn.execute("SELECT ts, provisional FROM market_value")
    }
    assert flags["2026-11-29T22:45:00Z"] == 0 and flags["2026-11-29T22:30:00Z"] == 1


def test_html_error_page_with_status_200_stores_nothing(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    body = b"<html><body>Service unavailable</body></html>"
    res = collect.run("elia_od_imbalance", conn, fetch=fake_fetch(body), raw_dir=tmp_path)
    assert (res.status, res.rows) == ("bad_response", 0)
    assert conn.execute("SELECT COUNT(*) FROM market_value").fetchone()[0] == 0
    assert conn.execute("SELECT status FROM fetch_log").fetchone()[0] == "bad_response"


def test_a_second_run_with_the_same_reply_changes_nothing(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    collect.run("elia_od_imbalance", conn, fetch=fake_fetch(elia_body), raw_dir=tmp_path)
    again = fake_fetch(elia_body)
    second = collect.run(
        "elia_od_imbalance",
        conn,
        fetch=lambda *a, **k: again(*a, **k).model_copy(
            update={"fetched_at": "2026-11-30T08:15:00Z"}
        ),
        raw_dir=tmp_path,
    )
    assert (second.status, second.rows) == ("unchanged", 0)  # same body: not parsed again
    assert conn.execute("SELECT COUNT(*), MAX(revision) FROM market_value").fetchone()[:] == (8, 0)


def stored(conn: sqlite3.Connection, series: str) -> list[str]:
    q = "SELECT ts FROM market_value WHERE series = ? ORDER BY ts"
    return [r["ts"] for r in conn.execute(q, (series,))]


@pytest.mark.parametrize(
    ("name", "periods"), [("ods134_2026-10-25.json", 100), ("ods134_2026-03-29.json", 92)]
)
def test_clock_change_days_store_without_gap_or_duplicate(
    conn: sqlite3.Connection, tmp_path: Path, name: str, periods: int
) -> None:
    res = collect.run("elia_od_imbalance", conn, fetch=fake_fetch(load(name)), raw_dir=tmp_path)
    assert res.rows == periods
    ts = [datetime.fromisoformat(t.replace("Z", "+00:00")) for t in stored(conn, "imbalance_price")]
    assert len(ts) == len(set(ts)) == periods
    assert {b - a for a, b in pairwise(ts)} == {timedelta(minutes=15)}
    collect.run("elia_od_imbalance", conn, fetch=fake_fetch(load(name)), raw_dir=tmp_path)
    assert len(stored(conn, "imbalance_price")) == periods  # a rerun adds no duplicate


def test_volumes_store_one_series_per_product_in_mw(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    res = collect.run(
        "elia_od_volumes", conn, fetch=fake_fetch(load("ods132_latest.json")), raw_dir=tmp_path
    )
    assert (res.status, res.rows) == ("ok", 6 * 8)
    series = {r[0] for r in conn.execute("SELECT DISTINCT series FROM market_value")}
    assert series == {
        "afrr_up", "mfrr_sa_up", "mfrr_da_up", "afrr_down", "mfrr_sa_down", "mfrr_da_down"
    }  # fmt: skip
    row = conn.execute(
        "SELECT value, unit, is_simulated FROM market_value WHERE series = ? AND ts = ?",
        ("afrr_down", "2026-11-29T22:45:00Z"),
    ).fetchone()
    assert tuple(row) == (23.948, "MW", 0)


def test_volumes_have_no_quality_field_so_validation_follows_the_15th_rule(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Fetched 30 Nov 2026: November is validated after 15 Dec; October was after 15 Nov."""
    nov = load("ods132_latest.json")
    collect.run("elia_od_volumes", conn, fetch=fake_fetch(nov), raw_dir=tmp_path)
    assert {r[0] for r in conn.execute("SELECT DISTINCT provisional FROM market_value")} == {1}
    old = json.loads(nov)
    for r in old["results"]:
        r["datetime"] = "2026-10-25T10:00:00+00:00"
    collect.run(
        "elia_od_volumes", conn, fetch=fake_fetch(json.dumps(old).encode()), raw_dir=tmp_path
    )
    flags = conn.execute("SELECT provisional FROM market_value WHERE ts LIKE '2026-10-25%'")
    assert {r[0] for r in flags} == {0}


def test_rows_before_the_end_of_the_simulated_period_are_flagged(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    register = load_register()
    register["elia_od_imbalance"] = register["elia_od_imbalance"].model_copy(
        update={"simulated_until": "2026-11-29T22:30:00Z"}
    )
    collect.run(
        "elia_od_imbalance", conn, fetch=fake_fetch(elia_body), raw_dir=tmp_path, register=register
    )
    flags = {
        r["ts"]: r["is_simulated"]
        for r in conn.execute("SELECT ts, is_simulated FROM market_value")
    }
    assert flags["2026-11-29T22:45:00Z"] == 0 and flags["2026-11-29T22:30:00Z"] == 0
    assert flags["2026-11-29T22:15:00Z"] == 1 and flags["2026-11-29T21:00:00Z"] == 1


def test_prices_are_not_simulated_by_default(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    collect.run("elia_od_imbalance", conn, fetch=fake_fetch(elia_body), raw_dir=tmp_path)
    assert conn.execute("SELECT MAX(is_simulated) FROM market_value").fetchone()[0] == 0


def test_a_missing_value_is_stored_empty_never_zero(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    data = json.loads(elia_body)
    data["results"][0]["imbalanceprice"] = None
    collect.run(
        "elia_od_imbalance", conn, fetch=fake_fetch(json.dumps(data).encode()), raw_dir=tmp_path
    )
    value = conn.execute(
        "SELECT value FROM market_value WHERE ts = ?", ("2026-11-29T22:45:00Z",)
    ).fetchone()[0]
    assert value is None


@pytest.mark.parametrize(
    "body",
    [b"", b"{}", b'{"results": "x"}', b'{"results": [{"datetime": "yesterday"}]}',
     b'{"results": [{"datetime": "2026-11-29T22:45:00+00:00", "qualitystatus": "NotValidated"}]}'],
)  # fmt: skip
def test_replies_of_the_wrong_shape_store_nothing(
    conn: sqlite3.Connection, tmp_path: Path, body: bytes
) -> None:
    res = collect.run("elia_od_imbalance", conn, fetch=fake_fetch(body), raw_dir=tmp_path)
    assert (res.status, res.rows) == ("bad_response", 0)
    assert conn.execute("SELECT COUNT(*) FROM market_value").fetchone()[0] == 0


def test_an_http_error_status_stores_nothing_and_is_logged_as_an_error(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    res = collect.run(
        "elia_od_imbalance", conn, fetch=fake_fetch(elia_body, status=503), raw_dir=tmp_path
    )
    assert (res.status, res.rows) == ("error", 0)
    log = conn.execute("SELECT status, error FROM fetch_log").fetchone()
    assert tuple(log) == ("error", "HTTP 503")


def test_system_imbalance_stores_one_mw_series_with_its_quality_status(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Recorded real ods162 reply: three quarter-hours, NotValidated and DataIssue."""
    body = load("ods162_latest.json")
    res = collect.run("elia_od_system_imbalance", conn, fetch=fake_fetch(body), raw_dir=tmp_path)
    assert (res.status, res.rows) == ("ok", 6)  # system imbalance and the price
    row = conn.execute(
        "SELECT series, value, unit, provisional, is_simulated FROM market_value"
        " WHERE series = 'system_imbalance' AND ts = ?",
        ("2026-12-02T23:15:00Z",),
    ).fetchone()
    assert tuple(row) == ("system_imbalance", -255.34, "MW", 1, 0)


def test_the_parser_is_picked_by_format_and_an_unknown_format_is_refused_before_fetching(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    register = load_register()
    register["elia_od_imbalance"] = register["elia_od_imbalance"].model_copy(
        update={"format": "csv"}
    )
    with pytest.raises(ValueError, match="no parser for format: csv"):
        collect.run(
            "elia_od_imbalance", conn, fetch=fake_fetch(elia_body), raw_dir=tmp_path,
            register=register,
        )  # fmt: skip
    assert conn.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0] == 0


def test_an_unchanged_body_is_still_parsed_when_provisional_depends_on_the_fetch_date(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """ods132 has no quality field: the same November body fetched after 15 Dec is validated."""
    body = load("ods132_latest.json")
    collect.run("elia_od_volumes", conn, fetch=fake_fetch(body), raw_dir=tmp_path)
    later, december = fake_fetch(body), {"fetched_at": "2026-12-16T08:00:00Z"}
    res = collect.run(
        "elia_od_volumes", conn, raw_dir=tmp_path,
        fetch=lambda *a, **k: later(*a, **k).model_copy(update=december),
    )  # fmt: skip
    assert res.status == "ok" and res.rows == 6 * 8
    current = {r["provisional"] for r in db.latest_rows(conn, "afrr_up", 96)}
    assert current == {0}


def test_an_hourly_resolution_code_is_stored_as_60_minutes(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    data = json.loads(elia_body)
    data["results"][0]["resolutioncode"] = "PT1H"
    body = json.dumps(data).encode()
    collect.run("elia_od_imbalance", conn, fetch=fake_fetch(body), raw_dir=tmp_path)
    q = "SELECT resolution_min FROM market_value WHERE ts = ?"
    assert conn.execute(q, ("2026-11-29T22:45:00Z",)).fetchone()[0] == 60


def test_a_time_without_a_time_zone_is_refused_not_shifted(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    rec = {
        "datetime": "2026-11-29T22:45:00",
        "qualitystatus": "NotValidated",
        "imbalanceprice": 1.0,
    }
    body = json.dumps({"results": [rec]}).encode()
    res = collect.run("elia_od_imbalance", conn, fetch=fake_fetch(body), raw_dir=tmp_path)
    assert (res.status, res.rows) == ("bad_response", 0)


NEAR = Path(__file__).parent / "fixtures" / "elia" / "ods162_latest.json"
SHARED = "2026-11-29T22:45:00Z"  # a period the ods134 fixture also holds
CURRENT = """SELECT m.value, f.source_id FROM market_value m JOIN fetch_log f ON f.id = m.fetch_id
WHERE m.series = 'imbalance_price' AND m.ts = ? ORDER BY m.revision DESC"""


def near_body(ts: str, price: float | None) -> bytes:
    """The recorded ods162 reply, its first record moved to `ts` with `price`."""
    data = json.loads(NEAR.read_bytes())
    data["results"] = [{**data["results"][0], "datetime": ts, "imbalanceprice": price}]
    return json.dumps(data).encode()


def collected(conn: sqlite3.Connection, tmp_path: Path, source: str, body: bytes) -> None:
    assert collect.run(source, conn, fetch=fake_fetch(body), raw_dir=tmp_path).status == "ok"


def test_the_near_real_time_feed_also_gives_the_imbalance_price(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    collected(conn, tmp_path, "elia_od_system_imbalance", NEAR.read_bytes())
    row = db.latest_rows(conn, "imbalance_price", 1)[0]
    assert (row["value"], row["provisional"]) == (248.615, 1)
    assert row["source_id"] == "elia_od_system_imbalance"


def test_the_near_real_time_price_never_replaces_the_published_one(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    collected(conn, tmp_path, "elia_od_imbalance", elia_body)
    collected(conn, tmp_path, "elia_od_system_imbalance", near_body(SHARED, 999.0))
    rows = conn.execute(CURRENT, (SHARED,)).fetchall()
    assert [tuple(r) for r in rows] == [(232.89, "elia_od_imbalance")]


def test_the_published_price_replaces_the_near_real_time_one(
    conn: sqlite3.Connection, tmp_path: Path, elia_body: bytes
) -> None:
    collected(conn, tmp_path, "elia_od_system_imbalance", near_body(SHARED, 999.0))
    collected(conn, tmp_path, "elia_od_imbalance", elia_body)
    assert tuple(conn.execute(CURRENT, (SHARED,)).fetchone()) == (232.89, "elia_od_imbalance")


def test_a_missing_near_real_time_price_is_not_stored(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    collected(conn, tmp_path, "elia_od_system_imbalance", near_body(SHARED, None))
    assert conn.execute(CURRENT, (SHARED,)).fetchall() == []
