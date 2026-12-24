"""Shared fixtures: a temporary database and the recorded Elia reply (real, ods134)."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from signal380 import db
from signal380.sources import Raw, record

FIXTURES = Path(__file__).parent / "fixtures"
FETCHED_AT = "2026-11-30T08:00:00Z"


def load(name: str) -> bytes:
    """A recorded real reply from tests/fixtures/elia/."""
    return (FIXTURES / "elia" / name).read_bytes()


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
