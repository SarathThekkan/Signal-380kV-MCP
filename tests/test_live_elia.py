"""Run by hand, uses the internet: the Elia catalogue still has the fields the code reads."""

import sqlite3
from pathlib import Path

import pytest

from signal380 import catalogue


@pytest.mark.live
def test_the_elia_catalogue_still_has_its_shape(conn: sqlite3.Connection, tmp_path: Path) -> None:
    assert catalogue.refresh(conn, raw_dir=tmp_path) >= 100
    flows = catalogue.load(conn, "ods026")
    assert flows is not None and flows.time_field == "datetime"
    assert {"controlarea", "physicalflowatborder"} <= {f.name for f in flows.fields}
    first, last = catalogue.coverage(conn, "ods026", raw_dir=tmp_path)
    assert first == "2014-12-31T23:00:00Z" and last is not None and last > "2026-12"
