"""Shared fixtures: a temporary database and the recorded Elia reply (real, ods134)."""

import gzip
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from querylog import name

from signal380 import catalogue, dataset, db
from signal380.sources import FetchError, Raw, record

FIXTURES = Path(__file__).parent / "fixtures"
FETCHED_AT = "2026-11-30T08:00:00Z"


def load(name: str) -> bytes:
    """A recorded real reply from tests/fixtures/elia/."""
    return (FIXTURES / "elia" / name).read_bytes()


@pytest.fixture(autouse=True)
def no_real_token(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never see the owner's token in .env: an empty value set here is not overwritten."""
    if not request.node.get_closest_marker("live"):
        monkeypatch.setenv("ENTSOE_TOKEN", "")


@pytest.fixture
def elia_body() -> bytes:
    return (FIXTURES / "elia" / "ods134_latest.json").read_bytes()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = db.connect(tmp_path / "signal.db")
    yield c
    c.close()


def fake_fetch(body: bytes, status: int = 200):  # type: ignore[no-untyped-def]
    """Stands in for sources.fetch: same Raw, and the same raw file and fetch_log row."""

    def fetch(
        source_id: str,
        params: dict[str, str | int] | None = None,
        *,
        conn: sqlite3.Connection | None = None,
        raw_dir: Path = Path("data/raw"),
    ) -> Raw:
        raw = Raw(
            source_id=source_id,
            url="https://opendata.elia.be/test",
            body=body,
            fetched_at=FETCHED_AT,
            status=status,
        )
        return record(conn, raw, raw_dir) if conn else raw

    return fetch


def recorded(name: str) -> bytes:
    """A recorded reply from tests/fixtures/mcp/ (see record_fixtures.py)."""
    return gzip.decompress((FIXTURES / "mcp" / f"{name}.json.gz").read_bytes())


class Elia:
    """Stands in for sources.fetch with the recorded Elia catalogue; `asked` lists the paths."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.failure = ""
        self.dates = json.loads(recorded("coverage"))

    def _body(self, path: str, params: dict[str, str | int]) -> bytes:
        if self.failure in ("wrong shape", "empty"):
            return b'{"a": 1}' if self.failure == "wrong shape" else b'{"results": []}'
        if path:
            return json.dumps(self.dates[path.removesuffix("/records")]).encode()
        return recorded(f"catalogue_{params['offset']}")

    def fetch(
        self,
        source_id: str,
        params: dict[str, str | int] | None = None,
        *,
        path: str = "",
        conn: sqlite3.Connection | None = None,
        raw_dir: Path = Path("data/raw"),
    ) -> Raw:
        self.asked.append(path)
        if not source_id.startswith("elia"):
            raise FetchError("only Elia is stood in for")
        if self.failure == "offline":
            raise FetchError("ConnectError")
        status = 503 if self.failure == "error page" else 200
        body = self._body(path, params or {})
        raw = Raw(source_id=source_id, url="https://opendata.elia.be/test", body=body,
                  fetched_at=FETCHED_AT, status=status)  # fmt: skip
        return record(conn, raw, raw_dir) if conn else raw


@pytest.fixture
def elia() -> Elia:
    return Elia()


NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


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
