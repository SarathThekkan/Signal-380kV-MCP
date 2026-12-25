"""get_data as an assistant calls it."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import Elia, Recorded
from mcp import Client
from test_mcp import text

from signal380 import catalogue, mcp_server

FLOWS = {"dataset": "ods026", "field": "physicalflowatborder", "start": "2026-01-01",
         "end": "2026-12-23", "step": "month"}  # fmt: skip


class Both:
    """The recorded catalogue, and the recorded or made-up query replies."""

    def __init__(self) -> None:
        self.elia, self.queries = Elia(), Recorded()

    def fetch(self, source_id: str, params: Any = None, *, path: str = "", **io: Any) -> Any:
        if path.endswith("/exports/json"):
            return self.queries.fetch(source_id, params, path=path, **io)
        return self.elia.fetch(source_id, params, path=path, **io)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def both() -> Both:
    found = Both()
    found.queries.now = datetime(2026, 12, 25, 12, tzinfo=UTC)
    return found


@pytest.fixture
async def client(tmp_path: Path, both: Both) -> AsyncIterator[Client]:
    server = mcp_server.create_server(
        tmp_path / "signal.db", fetch=both.fetch, today=lambda: date(2026, 12, 25)
    )
    async with Client(server) as c:
        yield c


@pytest.mark.anyio
async def test_place_becomes_a_filter(client: Client, both: Both) -> None:
    both.queries.body = b"[]"
    ask = {**FLOWS, "place": "Nemo Link"}
    result = await client.call_tool("get_data", ask)
    assert not result.is_error and result.structured_content is not None
    assert result.structured_content["filters"] == {"controlarea": "UnitedKingdom"}
    assert "controlarea='UnitedKingdom'" in str(both.queries.asked[0][1]["where"])


@pytest.mark.anyio
async def test_unknown_place_lists_known_ones(client: Client, both: Both) -> None:
    result = await client.call_tool("get_data", {**FLOWS, "place": "Spain"})
    assert result.is_error and "no suitable data" in text(result)
    for border in ("France", "Germany", "Luxembourg", "Netherlands", "UnitedKingdom"):
        assert border in text(result)
    assert not both.queries.asked


@pytest.mark.anyio
async def test_a_place_the_dataset_cannot_filter_on_is_no_suitable_data(client: Client) -> None:
    ask = {**FLOWS, "dataset": "ods134", "field": "imbalanceprice", "place": "France"}
    result = await client.call_tool("get_data", ask)
    assert result.is_error and "no suitable data" in text(result)


@pytest.mark.anyio
async def test_only_the_asked_split_values_are_returned(client: Client) -> None:
    ask = {"dataset": "ods201", "field": "generatedpower", "start": "2026-01-01",
           "end": "2026-12-23", "step": "month", "split_values": ["Nuclear", "Solar"]}  # fmt: skip
    result = await client.call_tool("get_data", ask)
    assert result.structured_content is not None and result.structured_content["rows"] == 24
    wrong = await client.call_tool("get_data", {**ask, "split_values": ["Coal"]})
    assert wrong.is_error and "no suitable data" in text(wrong) and "Nuclear" in text(wrong)


@pytest.mark.anyio
async def test_preview_is_at_most_20_rows(client: Client) -> None:
    result = await client.call_tool("get_data", FLOWS)
    assert result.structured_content is not None
    assert result.structured_content["rows"] == 60
    assert len(result.structured_content["preview"]) == 20


@pytest.mark.anyio
async def test_missing_token_gives_the_exact_text(client: Client, both: Both) -> None:
    ask = {"dataset": "core:day_ahead_price", "field": "value",
           "start": "2026-12-24", "end": "2026-12-24"}  # fmt: skip
    result = await client.call_tool("get_data", ask)
    assert result.is_error and catalogue.NO_TOKEN in text(result)
    assert not both.queries.asked


@pytest.mark.anyio
async def test_a_field_without_unit_says_so(client: Client, both: Both) -> None:
    both.queries.body = b"[]"
    ask = {"dataset": "ods032", "field": "loadfactor", "start": "2026-07-01", "end": "2026-07-02"}
    result = await client.call_tool("get_data", ask)
    assert result.structured_content is not None
    assert result.structured_content["unit"] is None
    assert "unit not given by the source" in result.structured_content["notes"]


@pytest.mark.anyio
async def test_the_result_says_which_way_is_positive_and_where_it_is_from(
    client: Client, both: Both
) -> None:
    result = await client.call_tool("get_data", FLOWS)
    assert result.structured_content is not None
    found = result.structured_content
    assert found["sign"] == "positive = export from Belgium, negative = import"
    assert found["source_url"] == "https://opendata.elia.be/explore/dataset/ods026/"
    assert "Elia" in found["credit"] and "CC BY 4.0" in found["credit"]
    both.queries.body = b"[]"
    ask = {**FLOWS, "dataset": "ods032", "field": "loadfactor"}
    plain = await client.call_tool("get_data", ask)
    assert plain.structured_content is not None and plain.structured_content["sign"] is None
    assert plain.structured_content["source_url"].endswith("/ods032/")


@pytest.mark.anyio
async def test_analyse_tool_returns_refs(client: Client) -> None:
    data = await client.call_tool("get_data", {**FLOWS, "place": "France"})
    assert data.structured_content is not None
    ask = {"method": "total", "data_ids": [data.structured_content["data_id"]]}
    result = await client.call_tool("analyse", ask)
    assert not result.is_error and result.structured_content is not None
    assert result.structured_content["numbers"][0]["ref"].startswith("res:")
    wrong = await client.call_tool("analyse", {**ask, "method": "guess"})
    assert wrong.is_error and "summary" in text(wrong)


@pytest.mark.anyio
async def test_plot_returns_a_png_and_text(client: Client) -> None:
    data = await client.call_tool("get_data", {**FLOWS, "place": "France"})
    assert data.structured_content is not None
    ask = {"data_ids": [data.structured_content["data_id"]], "kind": "bar"}
    result = await client.call_tool("plot", ask)
    assert not result.is_error
    assert [c.type for c in result.content] == ["image", "text"]
    assert "chart_id: c" in text(result) and "Elia" in text(result)


@pytest.mark.anyio
async def test_brief_and_report_tools(client: Client, tmp_path: Path) -> None:
    data = await client.call_tool("get_data", {**FLOWS, "place": "France"})
    assert data.structured_content is not None
    ask = {"method": "total", "data_ids": [data.structured_content["data_id"]]}
    result = await client.call_tool("analyse", ask)
    assert result.structured_content is not None
    ref = result.structured_content["numbers"][0]["ref"]
    lines = [{"text": "Imports from France were large", "ref": ref}]
    brief = await client.call_tool("make_brief", {"title": "France", "lines": lines})
    assert not brief.is_error and brief.structured_content is not None
    assert brief.structured_content["kept"] == 1
    sections = [{"heading": "Summary", "lines": lines}]
    report = await client.call_tool("make_report", {"title": "France", "sections": sections})
    assert not report.is_error and report.structured_content is not None
    assert (tmp_path / "reports" / report.structured_content["file_name"]).is_file()
