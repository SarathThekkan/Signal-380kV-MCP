"""Tools for briefs and reports."""

from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from signal380 import brief, db, report


def register(server: MCPServer, db_file: Path, *, today: Callable[[], date]) -> None:
    _register_report(server, db_file, today)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def make_brief(
        title: Annotated[str, Field(description="A short title without figures.")],
        lines: Annotated[
            list[brief.Line],
            Field(
                description="One statement and one ref each. Section: What changed, Why it "
                "matters or What comes next. Label: fact, interpretation, influence or scenario.",
                max_length=30,
            ),
        ],
        not_found: Annotated[
            list[str] | None, Field(description="What you looked for and did not find.")
        ] = None,
    ) -> brief.Brief:
        """Write a brief from statements. Each must cite the ref of a number from analyse or
        scenario; statements the number does not back are left out, with the reason. Show the
        returned text as it is and do not add statements to it."""
        try:
            with closing(db.connect(db_file)) as conn:
                return brief.make_brief(conn, title, lines, not_found or [], today())
        except ValueError as exc:
            raise ToolError(f"the brief could not be written: {exc}") from exc


def _register_report(server: MCPServer, db_file: Path, today: Callable[[], date]) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def make_report(
        title: Annotated[str, Field(description="A short title without figures.", max_length=100)],
        sections: Annotated[
            list[report.ReportSection],
            Field(
                description="Headings in this order: Summary, Key figures, Comparison, Notable "
                "periods, What we could not find. Each may hold lines (as in make_brief), "
                "table_refs, chart_ids from plot and not_found items. 'Data and method' is "
                "written for you.",
                max_length=6,
            ),
        ],
    ) -> report.Report:
        """Write a longer report as one HTML file on the reader's computer, checked like a
        brief. Tell the reader the file name and folder, and what was left out."""
        try:
            with closing(db.connect(db_file)) as conn:
                return report.make_report(conn, title, sections, db_file.parent / "reports",
                                          today())  # fmt: skip
        except (OSError, ValueError) as exc:
            raise ToolError(f"the report could not be written: {exc}") from exc
