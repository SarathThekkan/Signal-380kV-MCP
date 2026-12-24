"""ENTSO-E day-ahead price and actual load; the token never reaches logs or raw files."""

import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import FIXTURES, fake_fetch

from signal380 import cli, collect, db, sources

TOKEN = "secret-token-1234"  # noqa: S105 - a test value


def get(conn: sqlite3.Connection, tmp_path: Path, handler: object) -> sources.Raw:
    client = httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    return sources.fetch(
        "entsoe_day_ahead", {"periodStart": "202612010000"}, client=client, conn=conn,
        raw_dir=tmp_path,
    )  # fmt: skip


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources, "load_dotenv", lambda: False)
    monkeypatch.setenv("ENTSOE_TOKEN", TOKEN)


def everything(conn: sqlite3.Connection, tmp_path: Path, raw: sources.Raw | None) -> str:
    logged = str([tuple(r) for r in conn.execute("SELECT * FROM fetch_log")])
    files = "".join(p.read_text(errors="replace") + p.name for p in tmp_path.glob("*.raw"))
    return logged + files + (raw.url + raw.body.decode() if raw else "")


def test_the_token_is_sent_but_never_kept(
    conn: sqlite3.Connection, tmp_path: Path, token: None, caplog: pytest.LogCaptureFixture
) -> None:
    seen: list[httpx.URL] = []

    def echo(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, content=f"<a>you sent {TOKEN}</a>".encode())

    with caplog.at_level(logging.DEBUG, logger="httpx"):
        logging.getLogger("httpx").setLevel(logging.WARNING)
        raw = get(conn, tmp_path, echo)
    assert seen[0].params["securityToken"] == TOKEN
    assert seen[0].params["periodStart"] == "202612010000"
    assert TOKEN not in everything(conn, tmp_path, raw) + caplog.text
    assert "periodStart=202612010000" in raw.url
    assert logging.getLogger("httpx").level >= logging.WARNING  # its INFO line shows the address


def test_a_failed_request_does_not_log_the_token(
    conn: sqlite3.Connection, tmp_path: Path, token: None
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    with pytest.raises(sources.FetchError) as caught:
        get(conn, tmp_path, fail)
    assert TOKEN not in str(caught.value) + everything(conn, tmp_path, None)


def test_without_a_token_nothing_is_sent(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "load_dotenv", lambda: False)
    monkeypatch.delenv("ENTSOE_TOKEN", raising=False)
    with pytest.raises(sources.SourceError, match="ENTSOE_TOKEN"):
        get(conn, tmp_path, lambda r: pytest.fail("a request left the machine"))


def fixture(name: str) -> bytes:
    return (FIXTURES / "entsoe" / f"{name}_2026-12-01.xml").read_bytes()


def collected(
    conn: sqlite3.Connection, tmp_path: Path, source: str, body: bytes
) -> collect.RunResult:
    return collect.run(source, conn, fetch=fake_fetch(body), raw_dir=tmp_path)


def values(conn: sqlite3.Connection, series: str) -> list[sqlite3.Row]:
    return db.rows_between(conn, series, "2000", "2100")


@pytest.mark.parametrize(
    ("source", "name", "series", "unit", "first", "provisional"),
    [
        ("entsoe_day_ahead", "day_ahead", "day_ahead_price", "EUR/MWh", 50.5, 0),
        ("entsoe_load", "load", "load_actual", "MW", 8010, 1),
    ],
)
def test_the_sample_reply_gives_the_expected_rows(
    source: str, name: str, series: str, unit: str, first: float, provisional: int,
    conn: sqlite3.Connection, tmp_path: Path,
) -> None:  # fmt: skip
    result = collected(conn, tmp_path, source, fixture(name))
    rows = values(conn, series)
    assert (result.status, result.rows, len(rows)) == ("ok", 96, 96)
    assert (rows[0]["ts"], rows[0]["value"]) == ("2026-11-30T23:00:00Z", first)
    assert rows[-1]["ts"] == "2026-12-01T22:45:00Z"
    assert {(r["unit"], r["resolution_min"], r["provisional"]) for r in rows} == {
        (unit, 15, provisional)
    }
    assert collected(conn, tmp_path, source, fixture(name)).rows == 0


def document(points: str, extra: str = "") -> bytes:
    series = (
        "<TimeSeries><Period><timeInterval><start>2026-11-30T23:00Z</start>"
        "<end>2026-12-01T00:00Z</end></timeInterval><resolution>PT15M</resolution>"
        f"{points}</Period></TimeSeries>"
    )
    root = "Publication_MarketDocument"
    return f'{extra}<{root} xmlns="urn:x">{series}{series}</{root}>'.encode()


def point(position: int, price: float) -> str:
    return f"<Point><position>{position}</position><price.amount>{price}</price.amount></Point>"


def test_a_left_out_position_keeps_the_value_before_it_and_a_second_series_is_ignored(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    collected(conn, tmp_path, "entsoe_day_ahead", document(point(1, 10) + point(3, 30)))
    assert [r["value"] for r in values(conn, "day_ahead_price")] == [10, 10, 30, 30]


@pytest.mark.parametrize(
    "body",
    [
        b"<Acknowledgement_MarketDocument><Reason/></Acknowledgement_MarketDocument>",
        document(point(9, 1)),
        document(point(1, 1), '<!DOCTYPE x [<!ENTITY a "b">]>'),
        b"not xml <",
    ],
)
def test_an_unusable_reply_stores_nothing(
    body: bytes, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    assert collected(conn, tmp_path, "entsoe_day_ahead", body).status == "bad_response"
    assert values(conn, "day_ahead_price") == []


def test_a_run_without_a_period_asks_from_yesterday_to_after_tomorrow(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    seen: list[dict[str, str | int]] = []

    def fetch(source_id: str, params: dict[str, str | int], **kw: object) -> sources.Raw:
        seen.append(params)
        return fake_fetch(fixture("day_ahead"))(source_id, params, **kw)

    collect.run("entsoe_day_ahead", conn, fetch=fetch, raw_dir=tmp_path)
    asked = seen[0]
    assert asked["documentType"] == "A44"
    span = datetime.strptime(str(asked["periodEnd"]), "%Y%m%d%H%M") - datetime.strptime(
        str(asked["periodStart"]), "%Y%m%d%H%M"
    )
    assert timedelta(days=2, hours=23) <= span <= timedelta(days=3, hours=1)


def test_backfill_is_offered_only_for_json_sources() -> None:
    with pytest.raises(SystemExit):
        cli.main(["backfill", "entsoe_load", "2026-12-01", "2026-12-01"])
