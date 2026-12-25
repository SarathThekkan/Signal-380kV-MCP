"""The tool server: an assistant connects to it and calls its tools."""

from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from mcp.server import MCPServer

from signal380 import catalogue, mcp_briefing, mcp_data, sources
from signal380.rules import BRUSSELS

# The first 512 characters matter most: some assistants read no more.
INSTRUCTIONS = (
    "Use find_data to see which data exists before you answer a question about the Belgian "
    "electricity system, then get_data for the values and analyse for any calculation. "
    "Use only numbers returned by these "
    "tools. When a tool says "
    "'no suitable data', tell the reader; do not substitute other data."
)


def _today() -> date:
    return datetime.now(BRUSSELS).date()


def create_server(
    db_file: Path,
    *,
    fetch: catalogue.Fetch = sources.fetch,
    today: Callable[[], date] = _today,
) -> MCPServer:
    server = MCPServer("380kV Signal", instructions=INSTRUCTIONS)
    mcp_data.register(server, db_file, fetch=fetch, today=today)
    mcp_briefing.register(server, db_file, today=today)
    return server
