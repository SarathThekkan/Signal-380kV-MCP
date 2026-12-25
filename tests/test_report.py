"""The report: one HTML file from checked statements, stored tables and stored charts."""

import re
from datetime import date
from pathlib import Path
from typing import Any

from conftest import Get
from test_brief import france, line
from test_dataset import FLOW, Y2026

from signal380 import analysis, plots, report

TODAY = date(2026, 12, 24)
ENTSOE = "Contains ENTSO-E data that is not free to republish. Ask the owner before you share this."


def section(heading: str, **parts: Any) -> report.ReportSection:
    return report.ReportSection.model_validate({"heading": heading, **parts})


def built(get: Get, out: Path, *sections: report.ReportSection,
          title: str = "Nemo Link") -> tuple[report.Report, str]:  # fmt: skip
    made = report.make_report(get.conn, title, list(sections), out, TODAY)
    return made, (out / made.file_name).read_text(encoding="utf-8")


def full(get: Get, out: Path, title: str = "Nemo Link") -> tuple[report.Report, str]:
    ref = france(get)
    data_id = get("ods026", FLOW, Y2026, "month", controlarea="France").data_id
    chart = plots.make(get.conn, [data_id], "bar")
    return built(
        get,
        out,
        section("Summary", lines=[line("Imports from France were large", ref)]),
        section("Key figures", table_refs=[ref], chart_ids=[chart.chart_id]),
        section("Comparison"),
        title=title,
    )


def test_file_name_is_made_by_code(get: Get, tmp_path: Path) -> None:
    made, _ = full(get, tmp_path)
    assert re.fullmatch(r"2026-12-24-nemo-link-[0-9a-f]{4}\.html", made.file_name)
    odd, _ = built(get, tmp_path / "r", section("Summary"), title="../../x")
    assert [p.name for p in (tmp_path / "r").iterdir()] == [odd.file_name]
    assert odd.file_name.startswith("2026-12-24-x-")


def test_text_from_outside_stays_text(get: Get, tmp_path: Path) -> None:
    ref = france(get)
    bad = "<script>alert(1)</script> see https://bad.example"
    _, page = built(get, tmp_path, section("Summary", lines=[line(bad, ref)]), title="<script>")
    assert "<script" not in page and "&lt;script&gt;" in page
    assert 'href="https://bad.example' not in page


def test_no_external_address_except_source_links(get: Get, tmp_path: Path) -> None:
    _, page = full(get, tmp_path)
    links = re.findall(r'(?:href|src)="([^"#][^"]*)"', page)
    assert links and all(u.startswith("https://opendata.elia.be/") for u in links)
    assert "<link" not in page and "@import" not in page


def test_charts_are_inline_with_their_table(get: Get, tmp_path: Path) -> None:
    made, page = full(get, tmp_path)
    assert "<svg" in page and "<details>" in page and "2026-05" in page
    assert made.kept == 1 and made.dropped == []


def test_data_and_method_lists_every_ref(get: Get, tmp_path: Path) -> None:
    ref = france(get)
    _, page = built(get, tmp_path, section("Key figures", table_refs=[ref]))
    method = page[page.index("Data and method") :]
    for part in (ref, "ods026", "2026-01-01", "Fetched", "CC BY 4.0", "total"):
        assert part in method


def test_entsoe_values_carry_the_warning(get: Get, tmp_path: Path) -> None:
    ref = france(get)
    _, page = built(get, tmp_path, section("Key figures", table_refs=[ref]))
    assert ENTSOE not in page
    stored = get.conn.execute("SELECT data_id, body FROM selection").fetchall()
    for row in stored:
        body = row["body"].replace("Elia Open Data, CC BY 4.0", "ENTSO-E Transparency Platform")
        get.conn.execute("UPDATE selection SET body = ? WHERE data_id = ?", (body, row["data_id"]))
    _, page = built(get, tmp_path, section("Key figures", table_refs=[ref]))
    assert ENTSOE in page


def test_empty_section_is_left_out(get: Get, tmp_path: Path) -> None:
    _, page = full(get, tmp_path)
    assert "<h2>Summary</h2>" in page and "<h2>Comparison</h2>" not in page


def test_what_is_not_backed_is_dropped(get: Get, tmp_path: Path) -> None:
    ref = france(get)
    made, page = built(
        get,
        tmp_path,
        section("Summary", lines=[line("Imports were 99 TWh", ref)]),
        section("Key figures", table_refs=["res:00000000:x"], chart_ids=["cnone"]),
        section("What we could not find", not_found=["A gas price", "A price of 5 EUR/MWh"]),
    )
    assert made.kept == 0 and len(made.dropped) == 4
    assert "99 TWh" not in page and "A gas price" in page and "No suitable data" in page
    assert analysis.number(get.conn, ref) is not None
