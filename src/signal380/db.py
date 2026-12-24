"""SQLite store: WAL mode, schema from schema.sql, upsert that keeps every revision."""

import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = Path(__file__).with_name("schema.sql")
BUSY_TIMEOUT_S = 5.0
BOOKKEEPING = {"fetch_id"}  # which fetch wrote a row is not a change to its data


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the database in WAL mode (readers never block the writer) and create the tables."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    return conn


def insert(
    conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] | list[tuple[Any, ...]]
) -> None:
    """Run one parameterised write; `sql` is always a literal in the caller."""
    if isinstance(params, list):
        conn.executemany(sql, params)
    else:
        conn.execute(sql, params)
    conn.commit()


def _refuse(why: str) -> ValueError:
    return ValueError(f"refused: {why}")


def _columns(
    conn: sqlite3.Connection, table: str, rows: list[dict[str, Any]], key: tuple[str, ...]
) -> list[str]:
    """Check names against the real table; only names found there ever reach the SQL text."""
    cols = [r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (table,))]
    if not cols:
        raise _refuse(f"unknown table {table!r}")
    if not key or not set(key) <= set(cols):
        raise _refuse(f"unknown key columns {key!r}")
    for r in rows:
        if not set(r) <= set(cols) or not set(key) <= set(r):
            raise _refuse(f"row needs the key {key!r} and only columns of {table}")
    return cols


def _q(name: str) -> str:
    """Quote an identifier. Table and column names are the only text built into SQL; each was
    checked against pragma_table_info by _columns, and every value is a bound parameter."""
    return f'"{name}"'  # only ever called with names validated against the real table


def _write(
    conn: sqlite3.Connection, table: str, row: dict[str, Any], key: tuple[str, ...], revisions: bool
) -> bool:
    """Insert, or record changed data: a new fetch adds a row with the next revision where the
    table keeps revisions; otherwise the row is updated in place. True if the table changed."""
    where = " AND ".join(f"{_q(k)} = ?" for k in key)
    latest = f" ORDER BY {_q('revision')} DESC LIMIT 1" if revisions else ""
    kv = [row[k] for k in key]
    old = conn.execute(f"SELECT * FROM {_q(table)} WHERE {where}{latest}", kv).fetchone()  # noqa: S608  # nosec B608
    if old is not None and all(
        old[c] == row[c] for c in row if c not in key and c not in BOOKKEEPING
    ):
        return False
    if old is None or (revisions and old["fetch_id"] != row.get("fetch_id")):
        new = {**row, "revision": old["revision"] + 1} if old is not None else row
        names = ", ".join(_q(c) for c in new)
        marks = ", ".join("?" for _ in new)
        conn.execute(f"INSERT INTO {_q(table)} ({names}) VALUES ({marks})", list(new.values()))  # noqa: S608  # nosec B608
        return True
    if revisions:  # the same fetch wrote this period again: correct its own row only
        where, kv = f"{where} AND {_q('revision')} = ?", [*kv, old["revision"]]
    sets = ", ".join(f"{_q(c)} = ?" for c in row if c not in key)
    values = [v for c, v in row.items() if c not in key]
    conn.execute(f"UPDATE {_q(table)} SET {sets} WHERE {where}", values + kv)  # noqa: S608  # nosec B608
    return True


def upsert(
    conn: sqlite3.Connection, table: str, rows: list[dict[str, Any]], key: tuple[str, ...]
) -> int:
    """Insert new rows; changed data becomes a new revision row (or an in-place update where the
    table keeps no revisions). Returns rows inserted or revised; identical rows add nothing."""
    cols = _columns(conn, table, rows, key)
    conn.execute("BEGIN IMMEDIATE")  # hold the write lock from the first read: no lost revision
    try:
        changed = sum(_write(conn, table, r, key, "revision" in cols) for r in rows)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return changed


LATEST_ROWS = """
SELECT m.series, m.ts, m.resolution_min, m.value, m.unit, m.provisional, m.is_simulated,
       m.revision, m.fetch_id, f.fetched_at, f.source_id
FROM market_value m JOIN fetch_log f ON f.id = m.fetch_id
WHERE m.series = ? AND m.revision = (
    SELECT MAX(revision) FROM market_value WHERE series = m.series AND ts = m.ts)
ORDER BY m.ts DESC LIMIT ?
"""


BETWEEN = """
SELECT m.series, m.ts, m.resolution_min, m.value, m.unit, m.provisional, m.is_simulated,
       m.revision, m.fetch_id, f.fetched_at, f.source_id
FROM market_value m JOIN fetch_log f ON f.id = m.fetch_id
WHERE m.series = ? AND m.ts >= ? AND m.ts < ? AND m.revision = (
    SELECT MAX(revision) FROM market_value WHERE series = m.series AND ts = m.ts)
ORDER BY m.ts
"""


def rows_between(
    conn: sqlite3.Connection, series: str, since: str, until: str
) -> list[sqlite3.Row]:
    """Current values with since <= ts < until, oldest first."""
    return conn.execute(BETWEEN, (series, since, until)).fetchall()


def latest_rows(conn: sqlite3.Connection, series: str, limit: int) -> list[sqlite3.Row]:
    """Newest periods first, each at its current value (the latest revision) and its fetch."""
    return conn.execute(LATEST_ROWS, (series, limit)).fetchall()
