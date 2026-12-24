"""Tools for data and analysis."""

from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from signal380 import catalogue, db, sources


def register(
    server: MCPServer, db_file: Path, *, fetch: catalogue.Fetch, today: Callable[[], date]
) -> None:
    """Add the data tools. Each call opens its own database connection: calls may run in
    different threads."""
    raw_dir = db_file.parent / "raw"

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
    def find_data(
        quantity: Annotated[
            str,
            Field(
                description="Only the quantity, for example 'electricity import', 'energy mix', "
                "'imbalance price' or 'power plant outages'. No place or date."
            ),
        ],
        start: Annotated[date, Field(description="First day of the period, YYYY-MM-DD.")],
        end: Annotated[date, Field(description="Last day of the period, YYYY-MM-DD.")],
        place: Annotated[
            str | None,
            Field(
                description="A country or a link such as 'France' or 'Nemo Link'. "
                "Leave empty for the whole of Belgium."
            ),
        ] = None,
    ) -> catalogue.Found:
        """Find which datasets on the Belgian electricity system hold a quantity for a place and
        a period. Use it first, before any answer with figures. It returns the datasets, or the
        message 'no suitable data' with near misses and the reason for each."""
        try:
            with closing(db.connect(db_file)) as conn:
                catalogue.ensure(conn, fetch, raw_dir)
                return catalogue.find(
                    conn, quantity, place, start, end, today(), fetch=fetch, raw_dir=raw_dir
                )
        except (ValueError, sources.SourceError) as exc:
            raise ToolError(str(exc)) from exc
