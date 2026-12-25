"""Tools for data and analysis."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ImageContent, TextContent, ToolAnnotations
from pydantic import Field

from signal380 import analysis, catalogue, charts, dataset, db, plots, scenarios, sources
from signal380.readings import load_readings, load_terms


def _place_filter(conn: sqlite3.Connection, dataset_id: str, field: str,
                  place: str | None) -> dict[str, str]:  # fmt: skip
    """The filter a place name stands for in this dataset."""
    if place is None:
        return {}
    terms, found = load_terms(), catalogue.load(conn, dataset_id)
    names = {f.name for f in found.fields} if found else set()
    known = terms.place(place)
    if known is not None:
        if not known.field_values:  # all of Belgium
            return {}
        if matching := {k: v for k, v in known.field_values.items() if k in names}:
            return matching
    reading = load_readings().get((dataset_id, field))
    split = reading.split_by if reading else None
    places = sorted({p.field_values[split] for p in terms.places if split in p.field_values})
    listed = f"; known places: {', '.join(places)}" if places else "; it has no places"
    raise sources.SourceError(f"no suitable data for {place} in {dataset_id}{listed}")


def _not_set_up(dataset_id: str, conn: sqlite3.Connection) -> bool:
    found = catalogue.load(conn, dataset_id) if dataset_id.startswith("core:") else None
    source = sources.load_register().get(found.source_id) if found else None
    return source is not None and not sources.is_set_up(source)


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

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
    def get_data(
        dataset_id: Annotated[str, Field(alias="dataset", description="Id from find_data.")],
        field: Annotated[str, Field(description="Field with the values, from find_data.")],
        start: Annotated[date, Field(description="First Brussels day, YYYY-MM-DD.")],
        end: Annotated[date, Field(description="Last Brussels day, YYYY-MM-DD.")],
        place: Annotated[
            str | None, Field(description="A country or link such as 'France'. Empty: Belgium.")
        ] = None,
        split_values: Annotated[
            list[str] | None,
            Field(description="Keep only these parts, for example fuels such as 'Nuclear'."),
        ] = None,
        step: Annotated[
            dataset.Step,
            Field(description="'raw' for every period (up to 3 years), else 'day' or 'month'."),
        ] = "raw",
    ) -> dataset.Selection:
        """Get the values of one dataset for a period, with unit, direction, gaps and time of
        download. Returns a data_id for later calculations and at most 20 rows as a preview. Do
        not add up the preview: it is not the whole selection."""
        try:
            with closing(db.connect(db_file)) as conn:
                catalogue.ensure(conn, fetch, raw_dir)
                filters = _place_filter(conn, dataset_id, field, place)
                found = dataset.get_data(
                    conn, dataset_id, field, filters, start, end, step,
                    fetch=fetch, raw_dir=raw_dir, split_values=split_values,
                )  # fmt: skip
                if not found.rows and _not_set_up(dataset_id, conn):
                    raise ToolError(catalogue.NO_TOKEN)
                return found
        except (ValueError, sources.SourceError) as exc:
            raise ToolError(str(exc)) from exc

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
    def analyse(
        method: Annotated[str, Field(description=f"One of: {', '.join(analysis.METHODS)}.")],
        data_ids: Annotated[list[str], Field(description="Ids from get_data.", max_length=4)],
        options: Annotated[
            dict[str, Any] | None,
            Field(
                description="summary: per (all, hour, day, week, month). compare_periods: of "
                "(total, summary, share_of_total, usage_rate). usage_rate: capacity_mw, basis, "
                "per. lowest_periods: below (MW), count. around_event: start, end. "
                "similar_events: level. For 'how did X influence Y' add influence_of "
                "{name, start, end, units: plant names} to around_event or compare_periods."
            ),
        ] = None,
    ) -> analysis.Result:
        """Calculate from selections made with get_data. Never add or average values yourself:
        use this. Every number it returns has a ref; state numbers only with their ref's value,
        and repeat the notes that limit them. A result holds at most 300 numbers."""
        try:
            with closing(db.connect(db_file)) as conn:
                return analysis.analyse(conn, method, data_ids, options or {}, fetch=fetch)
        except (ValueError, sources.SourceError) as exc:
            raise ToolError(str(exc)) from exc

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
    def scenario(
        target: scenarios.Target,
        start: Annotated[date, Field(description="First day of the future period.")],
        end: Annotated[date, Field(description="Last day of the future period.")],
        assumptions: Annotated[
            list[scenarios.Assumption],
            Field(
                description="One to six. origin 'planned' needs message_ids of outage messages, "
                "'published' an outlook_id (datacentre_demand_2035), 'trend' the ref of a "
                "difference, 'user' the reader's own size in mwh. Never invent a size."
            ),
        ],
    ) -> scenarios.Scenario:
        """For questions about the future: if this happens, what may rise or fall, and by at most
        how much. It does not predict. Quote each sentence as it is, with its origin and
        warnings, and do not add the effects up."""
        try:
            with closing(db.connect(db_file)) as conn:
                return scenarios.scenario(
                    conn, target, start, end, assumptions, today(), fetch=fetch
                )
        except (ValueError, sources.SourceError) as exc:
            raise ToolError(str(exc)) from exc

    _register_plot(server, db_file)


def _register_plot(server: MCPServer, db_file: Path) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=False)
    def plot(
        data_ids: Annotated[
            list[str], Field(description="Ids from get_data.", min_length=1, max_length=6)
        ],
        kind: Annotated[
            plots.Kind,
            Field(description="line, bar (day or month rows) or share (parts, such as fuels)."),
        ] = "line",
    ) -> list[TextContent | ImageContent]:
        """Draw selections as one chart: a picture, then its caption, chart_id and data table.
        Show the caption with the chart. Give the chart_id to make_report to include it."""
        try:
            with closing(db.connect(db_file)) as conn:
                made = plots.make(conn, data_ids, kind)
        except (ValueError, sources.SourceError) as exc:
            raise ToolError(str(exc)) from exc
        image = Image(data=charts.png(made.spec), format="png").to_image_content()
        words = f"{made.caption}\nchart_id: {made.chart_id}\n\n{plots.table(made.spec, 40)}"
        return [image, TextContent(type="text", text=words)]
