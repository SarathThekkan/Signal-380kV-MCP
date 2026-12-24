"""The safe fetch. Redirects, size cap, timeout, raw store and run log (mocked transport)."""

import contextlib
import hashlib
import sqlite3
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from signal380 import db, sources
from signal380.sources import FetchError, Source, SourceError, fetch

HOST = "https://opendata.elia.be"
SOURCE = Source(
    id="s1",
    base_url=f"{HOST}/api/x",
    allowed_hosts=["opendata.elia.be"],
    refresh_min=15,
    terms_status="checked",
)


def client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def ok(body: bytes = b'{"a":1}') -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(200, content=body)


def logged(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM fetch_log").fetchall()


def test_raw_is_saved_with_its_fetch_time_and_logged(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    raw = fetch(
        "s1", register={"s1": SOURCE}, client=client(ok()), conn=conn, raw_dir=tmp_path / "raw"
    )
    (row,) = logged(conn)
    assert (row["id"], row["source_id"], row["status"]) == (raw.fetch_id, "s1", "ok")
    assert row["fetched_at"] == raw.fetched_at and raw.fetched_at.endswith("Z")
    assert row["fingerprint"] == hashlib.sha256(b'{"a":1}').hexdigest()
    assert Path(row["file_path"]).read_bytes() == b'{"a":1}'
    assert raw.fetched_at.replace(":", "") in Path(row["file_path"]).name


def test_a_redirect_inside_the_allowlist_is_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/x":
            return httpx.Response(302, headers={"location": "/api/moved"})
        return httpx.Response(200, content=b"final")

    raw = fetch("s1", register={"s1": SOURCE}, client=client(handler))
    assert raw.body == b"final" and raw.url.endswith("/api/moved")


@pytest.mark.parametrize(
    "target", ["https://evil.example/steal", "http://opendata.elia.be/plain", "ftp://x.example/f"]
)
def test_a_redirect_off_the_allowlist_is_refused_and_logged(
    conn: sqlite3.Connection, tmp_path: Path, target: str
) -> None:
    handler = lambda request: httpx.Response(302, headers={"location": target})  # noqa: E731
    with pytest.raises(FetchError, match="redirect"):
        fetch(
            "s1",
            register={"s1": SOURCE},
            client=client(handler),
            conn=conn,
            raw_dir=tmp_path / "raw",
        )
    (row,) = logged(conn)
    assert row["status"] == "error" and "redirect" in row["error"] and row["file_path"] is None
    assert not (tmp_path / "raw").exists()


def test_a_redirect_loop_is_stopped() -> None:
    handler = lambda request: httpx.Response(302, headers={"location": "/api/x"})  # noqa: E731
    with pytest.raises(FetchError, match="redirects"):
        fetch("s1", register={"s1": SOURCE}, client=client(handler))


@pytest.mark.parametrize("streamed", [False, True])
def test_a_body_over_the_cap_is_refused_and_not_stored(
    conn: sqlite3.Connection, tmp_path: Path, streamed: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if streamed:  # no Content-Length: the cap must hold while reading
            return httpx.Response(200, content=iter([b"a" * 6, b"a" * 6]))
        return httpx.Response(200, content=b"a" * 12)

    with pytest.raises(FetchError, match="size cap"):
        fetch(
            "s1", register={"s1": SOURCE}, client=client(handler), conn=conn,
            raw_dir=tmp_path / "raw", max_bytes=10,
        )  # fmt: skip
    (row,) = logged(conn)
    assert row["status"] == "error" and "size cap" in row["error"]
    assert not (tmp_path / "raw").exists()


def test_a_timeout_is_logged(conn: sqlite3.Connection, tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(FetchError, match="timeout"):
        fetch(
            "s1",
            register={"s1": SOURCE},
            client=client(handler),
            conn=conn,
            raw_dir=tmp_path / "raw",
        )
    (row,) = logged(conn)
    assert (row["status"], row["error"]) == ("error", "timeout") and row["seconds"] >= 0


def test_a_connection_failure_is_logged_without_the_message(conn: sqlite3.Connection) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret-token-in-url", request=request)

    with pytest.raises(FetchError, match="ConnectError") as info:
        fetch("s1", register={"s1": SOURCE}, client=client(handler), conn=conn)
    assert "secret-token" not in str(info.value)
    assert "secret-token" not in str(logged(conn)[0]["error"])


def test_http_errors_are_returned_and_logged_as_errors(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    handler = lambda request: httpx.Response(503, content=b"down")  # noqa: E731
    raw = fetch(
        "s1", register={"s1": SOURCE}, client=client(handler), conn=conn, raw_dir=tmp_path / "raw"
    )
    assert raw.status == 503
    assert (logged(conn)[0]["status"], logged(conn)[0]["error"]) == ("error", "HTTP 503")


def test_refusals_before_any_request_leave_no_log_row(conn: sqlite3.Connection) -> None:
    for source_id, reg in [
        ("nope", {"s1": SOURCE}),
        ("s1", {"s1": SOURCE.model_copy(update={"terms_status": "to_check"})}),
    ]:
        with pytest.raises(SourceError):
            fetch(source_id, register=reg, client=client(ok()), conn=conn)
    assert logged(conn) == []


def test_the_same_body_as_the_previous_good_fetch_is_logged_unchanged(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    def get(body: bytes) -> str:
        reg = {"s1": SOURCE}
        raw = fetch("s1", register=reg, client=client(ok(body)), conn=conn, raw_dir=tmp_path)
        return str(
            conn.execute("SELECT status FROM fetch_log WHERE id = ?", (raw.fetch_id,)).fetchone()[0]
        )

    assert [get(b"a"), get(b"a"), get(b"a"), get(b"b"), get(b"a")] == [
        "ok", "unchanged", "unchanged", "ok", "ok"
    ]  # fmt: skip


def test_a_body_repeating_a_failed_fetch_is_not_unchanged(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    reg = {"s1": SOURCE}
    first = fetch("s1", register=reg, client=client(ok(b"<html>")), conn=conn, raw_dir=tmp_path)
    db.insert(conn, "UPDATE fetch_log SET status = 'bad_response' WHERE id = ?", (first.fetch_id,))
    again = fetch("s1", register=reg, client=client(ok(b"<html>")), conn=conn, raw_dir=tmp_path)
    assert not again.unchanged
    assert (
        conn.execute("SELECT status FROM fetch_log WHERE id = ?", (again.fetch_id,)).fetchone()[0]
        == "ok"
    )


@pytest.mark.parametrize("status", [200, "timeout"])
def test_a_client_opened_by_fetch_is_closed_afterwards(
    monkeypatch: pytest.MonkeyPatch, status: int | str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if status == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, content=b"{}")

    opened: list[httpx.Client] = []
    real = httpx.Client

    def make(**kwargs: object) -> httpx.Client:
        opened.append(real(transport=httpx.MockTransport(handler)))
        return opened[-1]

    monkeypatch.setattr(sources.httpx, "Client", make)
    with contextlib.suppress(FetchError):
        fetch("s1", register={"s1": SOURCE})
    (client_,) = opened
    assert client_.is_closed


CATALOGUE = SOURCE.model_copy(update={"paths": "[a-z0-9_-]+(/exports/json|/records)?"})


def test_a_path_is_added_to_the_base_url() -> None:
    raw = fetch(
        "s1", {"limit": 1}, register={"s1": CATALOGUE}, client=client(ok()),
        path="ods026/exports/json",
    )  # fmt: skip
    assert raw.url == f"{HOST}/api/x/ods026/exports/json?limit=1"


@pytest.mark.parametrize(
    "bad",
    [
        "../secret",
        "ods026/exports/csv",
        "ods026/exports/json?x=1",
        "http://evil.test",
        "ods026\n",
        "@evil.test",
    ],
)
def test_a_path_outside_the_pattern_is_refused(conn: sqlite3.Connection, bad: str) -> None:
    with pytest.raises(SourceError, match="path not allowed"):
        fetch("s1", register={"s1": CATALOGUE}, client=client(ok()), conn=conn, path=bad)
    assert logged(conn) == []


def test_a_path_on_a_source_without_paths_is_refused() -> None:
    with pytest.raises(SourceError, match="path not allowed"):
        fetch("s1", register={"s1": SOURCE}, client=client(ok()), path="ods026")


def test_the_limits_of_a_source_override_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    small = SOURCE.model_copy(update={"max_bytes": 3, "timeout_s": 60.0})
    with pytest.raises(FetchError, match="size cap"):
        fetch("s1", register={"s1": small}, client=client(ok()))
    # a limit given by the caller still wins
    assert fetch("s1", register={"s1": small}, client=client(ok()), max_bytes=100).status == 200
    seen: list[object] = []
    real = httpx.Client

    def make(**kwargs: object) -> httpx.Client:
        seen.append(kwargs["timeout"])
        return real(transport=httpx.MockTransport(ok(b"{}")))

    monkeypatch.setattr(sources.httpx, "Client", make)
    fetch("s1", register={"s1": small})
    assert seen == [60.0]
