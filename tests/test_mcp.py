"""The tool server, called the way an assistant calls it, with the library's in-memory client."""

from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path

import pytest
from conftest import Elia
from mcp import Client

from signal380 import cli, db, mcp_server

ASK = {"quantity": "electricity import", "place": "France",
       "start": "2026-01-01", "end": "2026-12-23"}  # fmt: skip


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client(tmp_path: Path, elia: Elia) -> AsyncIterator[Client]:
    server = mcp_server.create_server(
        tmp_path / "signal.db", fetch=elia.fetch, today=lambda: date(2026, 12, 24)
    )
    async with Client(server) as c:
        yield c


def text(result: object) -> str:
    return " ".join(getattr(part, "text", "") for part in result.content)  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_find_data_returns_structured_hits(client: Client) -> None:
    result = await client.call_tool("find_data", ASK)
    assert not result.is_error and result.structured_content is not None
    assert result.structured_content["hits"][0]["dataset_id"] == "ods026"


@pytest.mark.anyio
async def test_the_catalogue_is_read_once_a_day(client: Client, elia: Elia, tmp_path: Path) -> None:
    await client.call_tool("find_data", ASK)
    await client.call_tool("find_data", ASK)
    assert elia.asked.count("") == 2  # the two pages of the catalogue, once
    conn = db.connect(tmp_path / "signal.db")
    db.insert(conn, "UPDATE dataset SET refreshed_at = ?", ("2026-01-01T00:00:00Z",))
    conn.close()
    await client.call_tool("find_data", ASK)
    assert elia.asked.count("") == 4


@pytest.mark.anyio
async def test_an_old_catalogue_is_used_when_elia_does_not_answer(
    client: Client, elia: Elia, tmp_path: Path
) -> None:
    await client.call_tool("find_data", ASK)
    conn = db.connect(tmp_path / "signal.db")
    db.insert(conn, "UPDATE dataset SET refreshed_at = ?", ("2026-01-01T00:00:00Z",))
    conn.close()
    elia.failure = "offline"
    result = await client.call_tool("find_data", ASK)
    assert not result.is_error


@pytest.mark.anyio
async def test_no_catalogue_and_no_answer_is_a_tool_error(client: Client, elia: Elia) -> None:
    elia.failure = "offline"
    result = await client.call_tool("find_data", ASK)
    assert result.is_error and "ConnectError" in text(result)


@pytest.mark.anyio
async def test_a_bad_period_is_a_tool_error_that_names_both_dates(client: Client) -> None:
    result = await client.call_tool(
        "find_data", {**ASK, "start": "2026-12-23", "end": "2026-01-01"}
    )
    assert result.is_error and "2026-12-23" in text(result) and "2026-01-01" in text(result)


@pytest.mark.anyio
async def test_text_that_is_not_a_date_is_a_tool_error(client: Client) -> None:
    result = await client.call_tool("find_data", {**ASK, "start": "last winter"})
    assert result.is_error


@pytest.mark.anyio
async def test_the_server_and_every_tool_say_when_to_use_them(client: Client) -> None:
    tools = (await client.list_tools()).tools
    assert [t.name for t in tools] == [
        "find_data",
        "get_data",
        "analyse",
        "scenario",
        "plot",
        "make_report",
        "make_brief",
    ]
    assert all(len(t.description or "") > 80 for t in tools)
    assert (client.instructions or "").startswith("Use find_data")
    assert "no suitable data" in (client.instructions or "")[:512]


@pytest.mark.anyio
async def test_nothing_is_printed_to_stdout(
    client: Client, capsys: pytest.CaptureFixture[str]
) -> None:
    await client.call_tool("find_data", ASK)
    assert capsys.readouterr().out == ""


def test_the_mcp_command_runs_the_server_and_prints_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    ran: list[Path] = []

    class Server:
        def run(self) -> None:
            ran.append(cli.DB_FILE)

    monkeypatch.setattr(cli, "DB_FILE", tmp_path / "signal.db")
    monkeypatch.setattr(mcp_server, "create_server", lambda db_file: Server())
    assert cli.main(["mcp"]) == 0
    assert ran == [tmp_path / "signal.db"] and capsys.readouterr().out == ""
