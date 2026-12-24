"""The search for data: 30 searches with a known right answer, and the rules behind them.

The dates are those Elia gave on 24 December 2026 (tests/fixtures/mcp/coverage.json.gz).
"""

import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
import yaml
from conftest import Elia

from signal380 import catalogue, db, sources
from signal380.catalogue import Found
from signal380.readings import load_terms

TODAY = date(2026, 12, 24)
SEARCHES = yaml.safe_load(
    sources.REGISTER.with_name("searches.yaml").read_text(encoding="utf-8")
)["searches"]  # fmt: skip
Find = Callable[..., Found]


@pytest.fixture
def find(
    conn: sqlite3.Connection, elia: Elia, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Find:
    monkeypatch.setattr(sources, "load_dotenv", lambda: False)
    monkeypatch.delenv("ENTSOE_TOKEN", raising=False)
    catalogue.refresh(conn, fetch=elia.fetch, raw_dir=tmp_path)

    def search(quantity: str, start: str, end: str, place: str | None = None) -> Found:
        return catalogue.find(
            conn, quantity, place, date.fromisoformat(start), date.fromisoformat(end),
            TODAY, fetch=elia.fetch, raw_dir=tmp_path,
        )  # fmt: skip

    return search


def gaps(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM gap").fetchall()


def ids(found: Found) -> list[str]:
    return [h.dataset_id for h in found.hits]


def test_at_least_27_of_30_searches_are_right(find: Find) -> None:
    wrong = []
    for s in SEARCHES:
        found = find(s["quantity"], str(s["start"]), str(s["end"]), s["place"])
        first = found.hits[0].dataset_id if found.hits else None
        if first != s["expect"]:
            wrong.append((s["quantity"], s["place"], s["expect"], first))
    assert len(SEARCHES) == 30 and len(wrong) <= 3, wrong


def test_all_five_gaps_are_reported(find: Find, conn: sqlite3.Connection) -> None:
    expected = [s for s in SEARCHES if s["expect"] is None]
    for s in expected:
        found = find(s["quantity"], str(s["start"]), str(s["end"]), s["place"])
        assert (s["quantity"], found.hits, found.message) == (s["quantity"], [], "no suitable data")
    assert len(expected) == len(gaps(conn)) == 5


def test_live_dataset_before_archive(find: Find) -> None:
    found = find("imbalance price", "2026-12-01", "2026-12-23")
    assert ids(found) == ["ods134"] and found.message == ""
    archive = next(m for m in found.near_misses if m.dataset_id == "ods047")
    assert "ends on 21 May 2024" in archive.why


def test_an_old_period_finds_the_archive(find: Find) -> None:
    assert ids(find("imbalance price", "2023-01-01", "2023-12-31")) == ["ods047"]


def test_today_is_found_in_the_live_dataset(find: Find) -> None:
    assert ids(find("imbalance price", "2026-12-24", "2026-12-24")) == ["ods162"]


def test_the_current_year_fits_with_its_last_date(find: Find) -> None:
    hit = find("imbalance price", "2026-01-01", "2026-12-31").hits[0]
    assert hit.dataset_id == "ods134" and "latest value: 23 December 2026" in hit.why


def test_plans_in_the_future_are_found(find: Find) -> None:
    assert ids(find("outages of power plants", "2027-01-01", "2027-12-31")) == ["ods202"]
    assert ids(find("grid outage", "2027-01-01", "2027-12-31")) == ["ods203"]


def test_measured_values_of_the_future_are_not_found(find: Find) -> None:
    found = find("imbalance price", "2027-01-01", "2027-12-31")
    assert found.hits == [] and found.message == "no suitable data"


def test_monthly_values_cover_their_whole_month(find: Find) -> None:
    assert ids(find("congestion costs", "2026-10-01", "2026-10-31")) == ["ods074"]
    late = find("congestion costs", "2026-12-01", "2026-12-23")
    assert late.hits == [] and "ends on 31 October 2026" in late.near_misses[0].why


def test_a_period_split_over_two_datasets_is_not_called_a_gap(
    find: Find, conn: sqlite3.Connection
) -> None:
    found = find("solar production", "2026-01-01", "2026-12-23")
    assert found.hits == [] and gaps(conn) == []
    assert "search again for each part" in found.message
    assert "ods032 until 25 October 2026" in found.message
    assert "ods209 from 26 October 2026" in found.message


def test_a_place_becomes_the_value_to_filter_on(find: Find) -> None:
    why = find("electricity import", "2026-01-01", "2026-12-23", "Frankrijk").hits[0].why
    assert "controlarea = France" in why
    nemo = find("physical flow", "2026-01-01", "2026-12-23", "nemo link").hits[0].why
    assert "controlarea = UnitedKingdom" in nemo and "1000 MW" in nemo


@pytest.mark.parametrize("place", ["Spain", "France"])
def test_a_place_the_data_does_not_hold_is_a_near_miss(find: Find, place: str) -> None:
    found = find("imbalance price", "2026-12-01", "2026-12-23", place)
    assert found.hits == [] and f"no separate values for {place}" in found.near_misses[0].why


def test_belgium_is_the_whole_dataset(find: Find) -> None:
    assert ids(find("imbalance price", "2026-12-01", "2026-12-23", "België")) == ["ods134"]


def test_words_outside_the_terms_are_looked_up_in_titles_and_fields(find: Find) -> None:
    assert "ods057" in ids(find("actual frequency", "2026-12-01", "2026-12-20"))
    assert "ods009" in ids(find("net transfer capacity", "2026-12-01", "2026-12-20", "UK"))


def test_at_most_five_hits(find: Find) -> None:
    assert len(find("forecast", "2026-12-01", "2026-12-20").hits) <= 5


@pytest.mark.parametrize("quantity", ["", "the", "?!"])
def test_a_search_without_words_is_refused(find: Find, quantity: str) -> None:
    with pytest.raises(ValueError, match="quantity"):
        find(quantity, "2026-12-01", "2026-12-20")


def test_an_end_before_the_start_is_refused(find: Find) -> None:
    with pytest.raises(ValueError, match=r"2026-12-20.*2026-12-01"):
        find("load", "2026-12-20", "2026-12-01")


def test_the_gap_row_holds_only_the_search(find: Find, conn: sqlite3.Connection) -> None:
    find("gas price", "2026-12-01", "2026-12-31", "Belgium")
    (row,) = gaps(conn)
    assert set(row.keys()) == {
        "id", "asked_at", "quantity", "place", "start", "end", "role", "why"
    }  # fmt: skip
    assert (row["quantity"], row["place"], row["start"]) == ("gas price", "Belgium", "2026-12-01")


def test_a_source_that_is_not_set_up_is_named(find: Find, conn: sqlite3.Connection) -> None:
    found = find("day-ahead price", "2026-12-01", "2026-12-23")
    text = "This needs the free ENTSO-E token. You can add it in Settings."
    assert found.hits == [] and found.message == text and gaps(conn) == []


def test_day_ahead_prices_are_found_when_stored(
    find: Find, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENTSOE_TOKEN", "x")
    db.insert(conn, "INSERT INTO fetch_log (id, source_id, fetched_at, status) VALUES (?,?,?,?)",
              ("f1", "entsoe_day_ahead", "2026-12-24T00:00:00Z", "ok"))  # fmt: skip
    db.insert(
        conn,
        "INSERT INTO market_value (series, ts, resolution_min, value, unit, provisional,"
        " is_simulated, fetch_id) VALUES (?,?,?,?,?,?,?,?)",
        [("day_ahead_price", ts, 15, 1.0, "EUR/MWh", 0, 0, "f1")
         for ts in ("2026-11-30T23:00:00Z", "2026-12-24T22:45:00Z")],
    )  # fmt: skip
    assert ids(find("wholesale price", "2026-12-01", "2026-12-23")) == ["core:day_ahead_price"]


def test_a_source_that_does_not_answer_is_an_error_and_not_a_gap(
    find: Find, elia: Elia, conn: sqlite3.Connection
) -> None:
    elia.failure = "offline"
    with pytest.raises(sources.SourceError):
        find("imbalance price", "2026-12-01", "2026-12-23")
    assert gaps(conn) == []


def test_every_term_points_to_a_dataset_and_field_that_exist(
    find: Find, conn: sqlite3.Connection
) -> None:
    terms = load_terms()
    for term in terms.terms:
        dataset = catalogue.load(conn, term.dataset)
        assert dataset is not None, term.dataset
        assert term.field is None or term.field in {f.name for f in dataset.fields}, term
    assert all(catalogue.load(conn, i) for i in [*terms.monthly, *terms.plans])
    assert all(p.source_url for p in terms.places if p.capacity_mw)
