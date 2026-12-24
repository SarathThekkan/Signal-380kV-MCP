"""Backfill <source> <from> <to>, one request per Brussels day, safe to cut and restart."""

import json
import re
import runpy
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import fake_fetch, load

from signal380 import cli, db
from signal380.sources import FetchError

SOURCE = "elia_od_imbalance"
DAYS = (date(2026, 10, 25), date(2026, 10, 27))  # from the 100-quarter-hour clock-change day
WHERE = re.compile(r"datetime >= date'([^']+)' AND datetime < date'([^']+)'")


def records() -> list[dict[str, Any]]:
    """The recorded 25 October day, and copies of it shifted one and two days later."""
    day = json.loads(load("ods134_2026-10-25.json"))["results"]
    out = list(day)
    for shift in (timedelta(days=1, hours=1), timedelta(days=2, hours=1)):
        for r in sorted(day, key=lambda r: str(r["datetime"]))[:96]:  # 24 hours, no overlap
            ts = datetime.fromisoformat(r["datetime"]) + shift
            out.append({**r, "datetime": ts.isoformat()})
    return out


class Elia:
    """Answers each date filter from the recorded rows; `fail_at` cuts the run at that request."""

    def __init__(self, fail_at: int | None = None) -> None:
        self.asked: list[tuple[str, str]] = []
        self.fail_at = fail_at

    def __call__(self, source_id: str, params: dict[str, str | int], **kw: Any) -> Any:
        found = WHERE.fullmatch(str(params["where"]))
        assert found and params["limit"] == 100
        self.asked.append((found[1], found[2]))
        if len(self.asked) == self.fail_at:
            raise FetchError("timeout")
        lo, hi = datetime.fromisoformat(found[1]), datetime.fromisoformat(found[2])
        rows = [r for r in records() if lo <= datetime.fromisoformat(r["datetime"]) < hi]
        return fake_fetch(json.dumps({"results": rows}).encode())(source_id, params, **kw)


def stored(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
    q = "SELECT series, ts, value, provisional, revision FROM market_value ORDER BY series, ts"
    return [tuple(r) for r in conn.execute(q)]


def test_one_request_per_brussels_day_with_both_ends_included(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    elia = Elia()
    cli.backfill(SOURCE, *DAYS, conn=conn, fetch=elia, raw_dir=tmp_path)
    assert elia.asked == [
        ("2026-10-25T00:00:00+02:00", "2026-10-26T00:00:00+01:00"),
        ("2026-10-26T00:00:00+01:00", "2026-10-27T00:00:00+01:00"),
        ("2026-10-27T00:00:00+01:00", "2026-10-28T00:00:00+01:00"),
    ]


def test_a_run_cut_in_half_and_restarted_ends_like_one_full_run(
    tmp_path: Path, conn: sqlite3.Connection
) -> None:
    full = db.connect(tmp_path / "full.db")
    assert cli.backfill(SOURCE, *DAYS, conn=full, fetch=Elia(), raw_dir=tmp_path) == 292
    with pytest.raises(cli.BackfillError, match="2026-10-26"):
        cli.backfill(SOURCE, *DAYS, conn=conn, fetch=Elia(fail_at=2), raw_dir=tmp_path)
    assert len(stored(conn)) == 100
    cli.backfill(SOURCE, *DAYS, conn=conn, fetch=Elia(), raw_dir=tmp_path)
    assert stored(conn) == stored(full)
    full.close()


def test_a_run_cut_between_the_fetch_log_and_the_rows_loses_nothing(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def killed(*_: Any) -> int:
        raise KeyboardInterrupt

    real = db.upsert
    with monkeypatch.context() as m:
        m.setattr(
            db, "upsert",
            lambda c, table, *a: killed() if table == "market_value" else real(c, table, *a),
        )  # fmt: skip
        with pytest.raises(KeyboardInterrupt):
            cli.backfill(SOURCE, DAYS[0], DAYS[0], conn=conn, fetch=Elia(), raw_dir=tmp_path)
    cli.backfill(SOURCE, DAYS[0], DAYS[0], conn=conn, fetch=Elia(), raw_dir=tmp_path)
    assert len(stored(conn)) == 100


def test_a_bad_reply_stops_the_run_naming_the_day(conn: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(cli.BackfillError, match=r"2026-10-25.*bad_response"):
        cli.backfill(SOURCE, *DAYS, conn=conn, fetch=fake_fetch(b"<html/>"), raw_dir=tmp_path)


def test_from_after_to_is_refused(conn: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(cli.BackfillError, match="after"):
        cli.backfill(SOURCE, DAYS[1], DAYS[0], conn=conn, fetch=Elia(), raw_dir=tmp_path)


def test_main_runs_the_backfill_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(cli, "DB_FILE", tmp_path / "cli.db")
    monkeypatch.setattr(cli, "backfill", lambda *a, **k: seen.append(a) or 5)
    assert cli.main(["backfill", SOURCE, "2026-10-25", "2026-10-27"]) == 0
    assert seen == [(SOURCE, *DAYS)]
    assert "5 rows" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args", [["nope", "2026-10-25", "2026-10-25"], [SOURCE, "2026-13-01", "x"]]
)
def test_main_reports_bad_arguments_with_a_failing_exit_code(
    args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "DB_FILE", tmp_path / "cli.db")
    with pytest.raises(SystemExit) as exit_:
        cli.main(["backfill", *args])
    assert exit_.value.code == 2


def test_python_dash_m_reaches_the_command_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["signal380", "backfill", "--help"])
    with pytest.raises(SystemExit) as exit_:
        runpy.run_module("signal380", run_name="__main__")
    assert exit_.value.code == 0
