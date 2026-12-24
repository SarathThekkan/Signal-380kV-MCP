"""The database layer. WAL mode, upsert with revisions, hostile input stays data."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from signal380 import db


def row(ts: str = "2026-11-29T22:45:00Z", value: float = 232.89, **over: Any) -> dict[str, Any]:
    base = {
        "series": "imbalance_price",
        "ts": ts,
        "resolution_min": 15,
        "value": value,
        "unit": "EUR/MWh",
        "provisional": 1,
        "is_simulated": 0,
        "fetch_id": "f1",
    }
    return {**base, **over}


KEY = ("series", "ts")


def count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM market_value").fetchone()[0])


def test_connect_uses_wal_and_creates_the_tables(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"fetch_log", "document", "market_value", "market_event", "user_setting"} <= names


def test_new_rows_are_inserted_with_revision_zero(conn: sqlite3.Connection) -> None:
    assert db.upsert(conn, "market_value", [row("t1"), row("t2")], KEY) == 2
    assert conn.execute("SELECT DISTINCT revision FROM market_value").fetchall()[0][0] == 0


def test_the_same_rows_twice_add_nothing(conn: sqlite3.Connection) -> None:
    db.upsert(conn, "market_value", [row("t1"), row("t2")], KEY)
    assert db.upsert(conn, "market_value", [row("t1"), row("t2")], KEY) == 0
    assert count(conn) == 2


def test_a_new_fetch_with_the_same_values_is_not_a_revision(conn: sqlite3.Connection) -> None:
    db.upsert(conn, "market_value", [row()], KEY)
    assert db.upsert(conn, "market_value", [row(fetch_id="f2")], KEY) == 0
    assert conn.execute("SELECT revision, fetch_id FROM market_value").fetchone()[:] == (0, "f1")


def test_a_revised_value_is_a_new_row_and_the_old_one_is_kept(conn: sqlite3.Connection) -> None:
    db.upsert(conn, "market_value", [row(value=232.89)], KEY)
    assert db.upsert(conn, "market_value", [row(value=240.0, fetch_id="f2")], KEY) == 1
    got = conn.execute("SELECT value, revision, fetch_id FROM market_value ORDER BY revision")
    assert [tuple(r) for r in got] == [(232.89, 0, "f1"), (240.0, 1, "f2")]
    assert db.upsert(conn, "market_value", [row(value=240.0, fetch_id="f3")], KEY) == 0
    assert count(conn) == 2


def test_the_current_value_query_returns_the_latest_fetch(conn: sqlite3.Connection) -> None:
    logs = [("f1", "s", "2026-11-30T08:00:00Z", "ok"), ("f2", "s", "2026-12-01T08:00:00Z", "ok")]
    db.insert(
        conn, "INSERT INTO fetch_log (id, source_id, fetched_at, status) VALUES (?, ?, ?, ?)", logs
    )
    db.upsert(conn, "market_value", [row(value=232.89), row("2026-11-29T22:30:00Z", 1.0)], KEY)
    db.upsert(conn, "market_value", [row(value=240.0, fetch_id="f2")], KEY)
    latest = db.latest_rows(conn, "imbalance_price", 5)
    assert [(r["ts"], r["value"], r["fetch_id"]) for r in latest] == [
        ("2026-11-29T22:45:00Z", 240.0, "f2"), ("2026-11-29T22:30:00Z", 1.0, "f1")
    ]  # fmt: skip


def test_validation_flipping_the_provisional_flag_is_a_revision(conn: sqlite3.Connection) -> None:
    db.upsert(conn, "market_value", [row()], KEY)
    assert db.upsert(conn, "market_value", [row(provisional=0, fetch_id="f2")], KEY) == 1
    assert count(conn) == 2


def test_the_same_fetch_writing_a_period_twice_keeps_one_row(conn: sqlite3.Connection) -> None:
    """A reply can hold the same period twice; its own row is corrected, no revision is added."""
    assert db.upsert(conn, "market_value", [row(value=1.0), row(value=2.0)], KEY) == 2
    got = conn.execute("SELECT value, revision FROM market_value").fetchall()
    assert [tuple(r) for r in got] == [(2.0, 0)]


def test_a_read_during_a_write_does_not_fail(tmp_path: Path) -> None:
    path = tmp_path / "shared.db"
    writer, reader = db.connect(path), db.connect(path)
    db.upsert(writer, "market_value", [row("t1")], KEY)
    writer.execute("BEGIN")
    writer.execute("INSERT INTO market_value VALUES ('s', 't2', 15, 1.0, 'EUR/MWh', 0, 0, 0, 'f1')")
    assert count(reader) == 1  # the open write is invisible, and does not block the read
    writer.commit()
    assert count(reader) == 2
    writer.close()
    reader.close()


def test_hostile_text_is_stored_as_data(conn: sqlite3.Connection) -> None:
    evil = "x'); DROP TABLE market_value; --"
    db.upsert(conn, "market_value", [row(unit=evil)], KEY)
    assert conn.execute("SELECT unit FROM market_value").fetchone()[0] == evil


@pytest.mark.parametrize(
    ("table", "rows", "key"),
    [
        ("nope", [row()], KEY),
        ("market_value; DROP TABLE fetch_log", [row()], KEY),
        ("market_value", [row(**{"bogus": 1})], KEY),
        ("market_value", [row()], ("series", "bogus")),
        ("market_value", [{"series": "s"}], KEY),
    ],
)
def test_unknown_names_and_missing_keys_are_refused(
    conn: sqlite3.Connection, table: str, rows: list[dict[str, Any]], key: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError, match="refused"):
        db.upsert(conn, table, rows, key)
    assert count(conn) == 0


def test_upsert_takes_the_write_lock_before_reading(conn: sqlite3.Connection) -> None:
    """Two writers (serve and backfill) must not both read revision 0 and both write 1."""
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    db.upsert(conn, "market_value", [row()], KEY)
    conn.set_trace_callback(None)
    first_read = next(i for i, sql in enumerate(statements) if 'FROM "market_value"' in sql)
    assert "BEGIN IMMEDIATE" in statements[:first_read]


def test_one_period_cannot_have_two_rows_with_the_same_revision(conn: sqlite3.Connection) -> None:
    db.upsert(conn, "market_value", [row()], KEY)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO market_value VALUES (?, ?, 15, 1.0, 'EUR/MWh', 0, 0, 0, 'f9')",
            ("imbalance_price", "2026-11-29T22:45:00Z"),
        )
