"""The two text feeds (recorded real replies) are stored as documents, each item once."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from conftest import FIXTURES, fake_fetch

from signal380 import cli, collect
from signal380.sources import load_register

FEEDS = {"eurlex_legislation": 100, "ec_energy_news": 30}


def feed(name: str) -> bytes:
    return (FIXTURES / "rss" / f"{name}.xml").read_bytes()


def run(conn: sqlite3.Connection, tmp_path: Path, source: str, body: bytes) -> collect.RunResult:
    return collect.run(source, conn, fetch=fake_fetch(body), raw_dir=tmp_path)


def docs(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM document ORDER BY rowid").fetchall()


def item(extra: str = "", link: str = "https://example.org/a", title: str = "T") -> bytes:
    return (
        f'<?xml version="1.0"?>{extra}<rss version="2.0"><channel><item><title>{title}</title>'
        f"<link>{link}</link><pubDate>Wed, 02 Dec 2026 00:00:00 +0100</pubDate>"
        "<description>&lt;p&gt;Grid &amp;amp; &lt;b&gt;balance&lt;/b&gt;&lt;/p&gt;</description>"
        "</item></channel></rss>"
    ).encode()


@pytest.mark.parametrize(("source", "count"), FEEDS.items())
def test_a_recorded_feed_gives_the_expected_documents_once(
    source: str, count: int, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    first = run(conn, tmp_path, source, feed(source))
    assert (first.status, first.rows, len(docs(conn))) == ("ok", count, count)
    assert run(conn, tmp_path, source, feed(source)).status == "unchanged"
    changed = feed(source).replace(b"<channel", b"<!-- later --><channel", 1)
    assert run(conn, tmp_path, source, changed).rows == 0
    assert len(docs(conn)) == count
    for d in docs(conn):
        assert d["source_id"] == source and d["url"].startswith("https://") and d["title"]
        assert d["language"] == "en" and d["fetch_id"] == first.fetch_id
        assert "/./" not in d["url"] and "<p>" not in d["text"]


def test_the_first_items_are_read_exactly(conn: sqlite3.Connection, tmp_path: Path) -> None:
    run(conn, tmp_path, "eurlex_legislation", feed("eurlex_legislation"))
    run(conn, tmp_path, "ec_energy_news", feed("ec_energy_news"))
    law = conn.execute("SELECT * FROM document WHERE source_id = 'eurlex_legislation'").fetchone()
    news = conn.execute("SELECT * FROM document WHERE source_id = 'ec_energy_news'").fetchone()
    assert (law["title"], law["doc_date"]) == ("CELEX:32022L2380R(02)", "2026-12-02")
    assert law["url"] == "https://eur-lex.europa.eu/legal-content/AUTO/?uri=CELEX:32022L2380R(02)"
    assert news["url"] == "https://ec.europa.eu/commission/presscorner/detail/en/ip_26_2614"
    assert news["title"].startswith("Commission welcomes political agreement")
    assert news["text"].startswith("The European Commission welcomes the provisional")


def test_markup_is_removed_and_the_date_is_the_publishers(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    assert run(conn, tmp_path, "ec_energy_news", item()).rows == 1
    assert (docs(conn)[0]["text"], docs(conn)[0]["doc_date"]) == ("Grid & balance", "2026-12-02")


@pytest.mark.parametrize(
    "body",
    [
        b"<html>down</html>",
        b"not xml <",
        item('<!DOCTYPE rss [<!ENTITY x "xxxxxxxxxx">]>', title="&x;"),
        item().decode().encode("utf-16"),
        item(link="javascript:alert(1)"),
        item(title=""),
    ],
)
def test_a_bad_or_hostile_feed_stores_nothing(
    body: bytes, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    assert run(conn, tmp_path, "ec_energy_news", body).status == "bad_response"
    assert docs(conn) == []


def test_the_registered_query_is_sent(conn: sqlite3.Connection, tmp_path: Path) -> None:
    seen: list[Any] = []

    def fetch(source_id: str, params: Any, **kw: Any) -> Any:
        seen.append(params)
        return fake_fetch(item())(source_id, params, **kw)

    for source in FEEDS:
        collect.run(source, conn, fetch=fetch, raw_dir=tmp_path)
    assert seen == [{"rssId": 162}, None]


def test_both_feeds_are_registered_as_checked_text_sources() -> None:
    register = load_register()
    for source in FEEDS:
        assert register[source].format == "rss" and register[source].terms_status == "checked"


def test_backfill_is_not_offered_for_a_feed() -> None:
    with pytest.raises(SystemExit):
        cli.main(["backfill", "ec_energy_news", "2026-12-01", "2026-12-01"])
