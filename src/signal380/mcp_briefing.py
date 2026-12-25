"""Tools for briefs and reports."""

from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from signal380 import brief, db


def register(server: MCPServer, db_file: Path, *, today: Callable[[], date]) -> None:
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
        with closing(db.connect(db_file)) as conn:
            return brief.make_brief(conn, title, lines, not_found or [], today())
