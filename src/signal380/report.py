"""The report: one HTML file with the checked statements, tables and charts. All text is
escaped; the only links are the sources of the stored data."""

import hashlib
import html
import re
import sqlite3
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from signal380 import brief, charts, plots

Heading = Literal[
    "Summary", "Key figures", "Comparison", "Notable periods", "Data and method",
    "What we could not find",
]  # fmt: skip
ENTSOE = "Contains ENTSO-E data that is not free to republish. Ask the owner before you share this."
STYLE = """
:root{color-scheme:light dark}
body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;
color:#1b1b19;background:#fcfcfb}
h1,h2{line-height:1.2}
.facts{color:#52514e;font-size:.85rem}
table{border-collapse:collapse;width:100%;font-size:.85rem;margin:1rem 0}
th,td{border-bottom:1px solid #d8d7d2;padding:.3rem .5rem;text-align:left;vertical-align:top}
figure{margin:1.5rem 0}
figure svg{max-width:100%;height:auto;background:#fff}
@media (prefers-color-scheme:dark){body{color:#ecebe6;background:#1b1b19}
.facts{color:#b5b4ae}th,td{border-color:#3d3d3a}a{color:#7fb2ee}}
@media print{body{margin:0;color:#000;background:#fff}}
"""


class ReportSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    heading: Heading
    lines: list[brief.Line] = Field(default=[], max_length=30)
    table_refs: list[str] = Field(default=[], max_length=50)
    chart_ids: list[str] = Field(default=[], max_length=6)
    not_found: list[str] = Field(default=[], max_length=20)


class Report(BaseModel):
    file_name: str
    folder: str
    kept: int
    dropped: list[brief.Dropped]


def _e(text: str) -> str:
    return html.escape(text, quote=True)


def _source(credit: str, url: str) -> str:
    link = f' <a href="{_e(url)}">source</a>' if url.startswith("https://") else ""
    return _e(credit) + link


def _table(head: list[str], rows: list[list[str]]) -> str:
    """Cells are HTML: the caller escapes them."""
    top = "".join(f"<th>{name}</th>" for name in head)
    body = "".join(f"<tr>{''.join(f'<td>{c}</td>' for c in row)}</tr>" for row in rows)
    return f"<table><thead><tr>{top}</tr></thead><tbody>{body}</tbody></table>"


class _Page:
    """Builds the sections and remembers what was used and what was left out."""

    def __init__(self, conn: sqlite3.Connection, today: date) -> None:
        self.conn, self.today = conn, today
        self.used: dict[str, brief.Known] = {}
        self.dropped: list[brief.Dropped] = []
        self.credits: list[str] = []
        self.kept = 0
        self.scenarios: dict[str, str] = {}  # what-if items, shown under their own heading

    def _what_if(self, known: brief.Known) -> None:
        self.scenarios[known.number.ref] = (f"<li>{_e(known.number.label)} "
            f'<span class="facts">({_e(brief.origin(known))})</span></li>')  # fmt: skip

    def possible(self) -> str:
        items = "".join(self.scenarios.values())
        return f"<section><h2>{brief.SCENARIOS}</h2><ul>{items}</ul></section>" if items else ""

    def _lines(self, lines: list[brief.Line]) -> str:
        kept, dropped = brief.checked(self.conn, lines, self.today)
        self.dropped += dropped
        self.kept += len(kept)
        items = []
        for one, known in kept:
            self.used[one.ref] = known
            if known.method == "scenario":
                items.append(
                    f"<li>{_e(known.number.label)} "
                    f'<span class="facts">({_e(brief.origin(known))})</span></li>'
                )
                continue
            facts = _e("; ".join(brief.facts(known.number)))
            text = _e(brief.PREFIX.get(one.label, "") + one.text)
            notes = known.notes if one.label == "influence" else []
            extra = "".join(f'<br><span class="facts">Note: {_e(n)}</span>' for n in notes)
            items.append(f'<li>{text} <span class="facts">({facts})</span>{extra}</li>')
        return f"<ul>{''.join(items)}</ul>" if items else ""

    def _figures(self, refs: list[str]) -> str:
        rows = []
        for ref in refs:
            known = brief.look_up(self.conn, ref)
            if known is None:
                self.dropped.append(brief.Dropped(text=ref, why="unknown ref"))
                continue
            self.used[ref] = known
            if known.method == "scenario":
                self._what_if(known)
                continue
            n = known.number
            gaps = "; ".join(brief.facts(n)[2:])
            rows.append([_e(n.label), brief.amount(n.value), _e(n.unit), _e(brief.period(n)),
                         _e(gaps)])  # fmt: skip
        head = ["Quantity", "Value", "Unit", "Period", "Data gaps"]
        return _table(head, rows) if rows else ""

    def _chart(self, chart_id: str) -> str:
        found = plots.stored(self.conn, chart_id)
        if found is None:
            self.dropped.append(brief.Dropped(text=chart_id, why="unknown chart_id"))
            return ""
        self.credits.append(found.caption)
        data = [
            [_e(str(p["t"])), _e(str(p["series"])),
             "no value" if p["value"] is None else brief.amount(p["value"]), _e(str(p["unit"]))]
            for p in plots.points(found.spec)
        ]  # fmt: skip
        table = _table(["Time or part", "Series", "Value", "Unit"], data)
        return (f"<figure>{charts.svg(found.spec)}<figcaption class=\"facts\">"
                f"{_e(found.caption)}</figcaption><details><summary>Data of this chart</summary>"
                f"{table}</details></figure>")  # fmt: skip

    def section(self, section: ReportSection) -> str:
        missing, refused = brief.free_text(section.not_found)
        self.dropped += refused
        body = self._lines(section.lines) + self._figures(section.table_refs)
        body += "".join(self._chart(i) for i in section.chart_ids)
        body += f"<ul>{''.join(f'<li>{_e(m)}</li>' for m in missing)}</ul>" if missing else ""
        return f"<section><h2>{section.heading}</h2>{body}</section>" if body else ""

    def method(self) -> str:
        """Where every number came from."""
        rows = []
        for ref, known in self.used.items():
            data = [
                [_e(name), _e(span), _e(f"Fetched {fetched}"), _source(credit, url)]
                for name, span, fetched, credit, url in brief.sources_of(known)
            ] or [["", _e(brief.period(known.number)), "", _e(brief.origin(known))]]  # fmt: skip
            credits = [credit for *_, credit, _ in brief.sources_of(known)]
            self.credits += [*credits, brief.origin(known)]
            rows += [[_e(ref), _e(known.method), *cells] for cells in data]
        if not rows:
            return ""
        head = ["Ref", "Method", "Dataset", "Period", "Fetch time", "Licence and source"]
        note = '<p class="facts">Totals, shares and averages calculated by 380kV Signal.</p>'
        limits = "".join(f"<li>{_e(n)}</li>" for n in brief.notes_of(list(self.used.values())))
        body = note + _table(head, rows) + (f"<ul>{limits}</ul>" if limits else "")
        return f"<section><h2>Data and method</h2>{body}</section>"


def _file_name(title: str, page: str, today: date) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "report"
    return f"{today.isoformat()}-{words}-{hashlib.sha256(page.encode()).hexdigest()[:4]}.html"


def make_report(
    conn: sqlite3.Connection,
    title: str,
    sections: list[ReportSection],
    out_dir: Path,
    today: date,
) -> Report:
    """Write the report into `out_dir` under a name made here."""
    page = _Page(conn, today)
    titles, refused = brief.free_text([title])
    page.dropped += refused
    name = titles[0] if titles else "Report"
    order = list(Heading.__args__)  # type: ignore[attr-defined]
    ordered = sorted(sections, key=lambda s: order.index(s.heading))
    before = [page.section(s) for s in ordered if s.heading != "What we could not find"]
    after = [page.section(s) for s in ordered if s.heading == "What we could not find"]
    before.append(page.possible())
    if not page.used and not page.credits:
        before.append("<p>No suitable data for these statements.</p>")
    body = "".join([*before, page.method(), *after])
    if any("ENTSO-E" in credit for credit in page.credits):
        body = f"<p><strong>{ENTSOE}</strong></p>{body}"
    text = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_e(name)}</title><style>{STYLE}</style></head><body><h1>{_e(name)}</h1>"
        f'<p class="facts">As of {today.isoformat()}.</p>{body}</body></html>'
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    file_name = _file_name(name, text, today)
    (out_dir / file_name).write_text(text, encoding="utf-8")
    return Report(file_name=file_name, folder=str(out_dir), kept=page.kept, dropped=page.dropped)
