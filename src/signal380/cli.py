"""Command line: `backfill <source> <from> <to>` and `mcp`, after `python -m signal380`."""

import argparse
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from signal380 import collect, db, mcp_server, sources
from signal380.rules import BRUSSELS

DB_FILE = sources.RAW_DIR.parent / "signal.db"


class BackfillError(Exception):
    """The run stopped; days before the named one are stored and a rerun is safe."""


def _midnight(day: date) -> str:
    return datetime(day.year, day.month, day.day, tzinfo=BRUSSELS).isoformat()


def backfill(
    source_id: str,
    first: date,
    last: date,
    *,
    conn: sqlite3.Connection,
    fetch: collect.Fetch = sources.fetch,
    raw_dir: Path = sources.RAW_DIR,
) -> int:
    """Collect the Brussels days `first` to `last`, both included, one request each (at most 100
    quarter-hours). Stored rows are only revised when they differ, so a rerun adds no duplicate.
    Returns rows inserted or revised."""
    if first > last:
        raise BackfillError(f"{first} is after {last}")
    total = 0
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        lo, hi = _midnight(day), _midnight(day + timedelta(days=1))
        params: dict[str, str | int] = {
            "limit": 100,
            "order_by": "datetime",
            "where": f"datetime >= date'{lo}' AND datetime < date'{hi}'",
        }
        try:
            result = collect.run(source_id, conn, params, fetch=fetch, raw_dir=raw_dir)
        except sources.SourceError as exc:
            raise BackfillError(f"stopped at {day}: {exc}") from exc
        if result.status != "ok" and result.status != "unchanged":
            raise BackfillError(f"stopped at {day}: {result.status}")
        total += result.rows
    return total


def _backfill(args: argparse.Namespace, conn: sqlite3.Connection) -> str:
    rows = backfill(args.source, args.first, args.last, conn=conn)
    return f"{args.source}: {rows} rows inserted or revised"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="signal380")
    commands = parser.add_subparsers(dest="command", required=True)
    fill = commands.add_parser("backfill", help="load past days of one source")
    register = sources.load_register().items()
    with_series = sorted(i for i, s in register if s.series and s.format == "json")
    fill.add_argument("source", choices=with_series)
    fill.add_argument("first", type=date.fromisoformat, metavar="from", help="YYYY-MM-DD")
    fill.add_argument("last", type=date.fromisoformat, metavar="to", help="YYYY-MM-DD, included")
    fill.set_defaults(run=_backfill)
    commands.add_parser("mcp", help="run the tool server for Claude, ChatGPT or Gemini")
    args = parser.parse_args(argv)
    if args.command == "mcp":  # standard output carries the protocol: print nothing
        mcp_server.create_server(DB_FILE).run()
        return 0
    conn = db.connect(DB_FILE)
    try:
        print(args.run(args, conn))
    except (BackfillError, ValueError, RuntimeError) as exc:
        print(exc)
        return 1
    finally:
        conn.close()
    return 0
