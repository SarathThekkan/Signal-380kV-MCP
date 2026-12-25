"""Charts of stored selections. Every point is a row's value or the average of rows; one axis
per unit; the caption is written here."""

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel

from signal380 import analysis, methods
from signal380.charts import CATEGORIES
from signal380.methods import Series, bucket_days
from signal380.rules import BRUSSELS

Kind = Literal["line", "bar", "share"]
MOST_SERIES, LARGEST, MOST_POINTS = 6, 5, 1000
Point = dict[str, Any]


def _wall(ts: str) -> str:
    return datetime.fromisoformat(ts).astimezone(BRUSSELS).strftime("%Y-%m-%dT%H:%M")


def _value(row: dict[str, Any]) -> float | None:
    if "bucket" not in row:
        return None if row["value"] is None else float(row["value"])
    return None if not row["count"] else float(row["total"] / row["count"])


def _period(s: Series) -> tuple[str, str]:
    """The first and last Brussels day with rows."""
    if s.step != "raw":
        first = str(s.first or bucket_days(s.rows[0]["bucket"])[0])
        return first, str(s.last or bucket_days(s.rows[-1]["bucket"])[1])
    return _wall(s.rows[0]["ts"])[:10], _wall(s.rows[-1]["ts"])[:10]


def _parts(s: Series) -> dict[str, list[dict[str, Any]]]:
    """The rows of each part; all but the five largest are added up as 'Other'."""
    found: dict[str, list[dict[str, Any]]] = {}
    for row in s.rows:
        found.setdefault(row["split"] or "", []).append(row)
    if len(found) <= MOST_SERIES:
        return found
    size = {k: sum(abs(_value(r) or 0) for r in v) for k, v in found.items()}
    keep = sorted(size, key=lambda k: -size[k])[:LARGEST]
    other: dict[str, dict[str, Any]] = {}
    for name in size.keys() - set(keep):
        for row in found[name]:
            key = row.get("ts") or row["bucket"]
            into = other.setdefault(key, {**row, "split": "Other", "value": None,
                                          "total": None, "count": 0})  # fmt: skip
            for column in ("value", "total"):
                if row.get(column) is not None:
                    into[column] = (into[column] or 0) + row[column]
            into["count"] = max(into["count"], row.get("count", 0))
    return {**{k: found[k] for k in keep}, "Other": [other[k] for k in sorted(other)]}


def _daily(rows: list[dict[str, Any]]) -> list[Point]:
    days: dict[str, list[float]] = {}
    for row in rows:
        if (value := _value(row)) is not None:
            days.setdefault(_wall(row["ts"])[:10], []).append(value)
    return [{"t": day, "value": sum(v) / len(v)} for day, v in days.items()]


def _timed(rows: list[dict[str, Any]]) -> list[Point]:
    """One point per period; a period that is not there gets an empty point."""
    found: list[Point] = []
    expected = None
    for row in rows:
        at = datetime.fromisoformat(row["ts"])
        step = timedelta(minutes=row["minutes"] or 15)
        while expected is not None and expected < at:
            found.append({"t": _wall(expected.isoformat()), "value": None})
            expected += step
        found.append({"t": _wall(row["ts"]), "value": _value(row)})
        expected = at + step
    return found


def _series_points(s: Series, rows: list[dict[str, Any]]) -> list[Point]:
    if s.step != "raw":
        return [{"t": r["bucket"], "value": _value(r)} for r in rows]
    return _daily(rows) if len(rows) > MOST_POINTS else _timed(rows)


def _names(many: list[Series]) -> list[str]:
    """A short name per selection, made longer until no two are the same."""
    words = [s.name.split(" ") for s in many]
    short = [" ".join(w[2:]) or " ".join(w[1:]) or w[0] for w in words]
    longer = [" ".join(w[1:]) or w[0] for w in words]
    periods = [f"{_period(s)[0]} to {_period(s)[1]}" for s in many]
    dated = [f"{name} {period}" for name, period in zip(longer, periods, strict=True)]
    for names in (short, longer, periods, dated):
        if len(set(names)) == len(names):
            return names
    return [f"{name} ({index})" for index, name in enumerate(dated, start=1)]


def _lines(many: list[Series]) -> list[Point]:
    found = []
    for name, s in zip(_names(many), many, strict=True):
        parts = _parts(s)
        for part, rows in parts.items():
            label = part or name
            if part and len(many) > 1 and part != name:
                label = f"{part}, {name}"
            unit = s.unit or "unit not given"
            found += [{**p, "series": label, "unit": unit} for p in _series_points(s, rows)]
    if len({p["series"] for p in found}) > MOST_SERIES:
        raise ValueError("a chart holds at most six series; choose fewer selections or parts")
    return found


def _indexed(data: list[Point]) -> tuple[list[Point], str] | None:
    """Each series as 100 in the first period all of them have, and that period."""
    held: dict[str, dict[str, float]] = {}
    for p in data:
        if p["value"] is not None and p["value"] > 0:
            held.setdefault(p["series"], {})[p["t"]] = p["value"]
    shared = set.intersection(*(set(v) for v in held.values())) if held else set()
    if len(held) < len({p["series"] for p in data}) or not shared:
        return None
    base = min(shared)
    found = [{**p, "index": None if p["value"] is None
              else round(100 * p["value"] / held[p["series"]][base], 2)} for p in data]  # fmt: skip
    return found, base


def _one_index(data: list[Point], base: str, color: dict[str, Any]) -> dict[str, Any]:
    panel = _panel(data, f"index, {base} = 100", "line", True, color)
    panel["encoding"]["y"]["field"] = "index"
    return panel


def _color(data: list[Point]) -> dict[str, Any]:
    names = list(dict.fromkeys(p["series"] for p in data))
    legend = {"orient": "bottom", "labelLimit": 600} if len(names) > 1 else None
    return {"field": "series", "type": "nominal", "title": None,
            "scale": {"domain": names, "range": CATEGORIES[: len(names)]},
            "legend": legend}  # fmt: skip


def _panel(data: list[Point], unit: str, kind: Kind, bucketed: bool,
           color: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    ordinal = bucketed or kind == "bar"
    x: dict[str, Any] = {"field": "t", "type": "ordinal" if ordinal else "temporal",
                         "title": "Europe/Brussels", "axis": {"labelOverlap": True}}  # fmt: skip
    if not ordinal:
        x["scale"] = {"type": "utc"}
    encoding = {"x": x, "y": {"field": "value", "type": "quantitative", "title": unit},
                "color": color}  # fmt: skip
    mark: dict[str, Any] = {"type": "line", "strokeWidth": 2,
                            "invalid": "break-paths-show-path-domains"}  # fmt: skip
    if kind == "bar":
        mark, encoding["xOffset"] = {"type": "bar"}, {"field": "series", "sort": None}
    return {"data": {"values": data}, "width": 640, "height": 260, "mark": mark,
            "encoding": encoding}  # fmt: skip


def _shares(many: list[Series]) -> dict[str, Any]:
    if len(many) > 2:
        raise ValueError("a share chart compares at most two selections")
    values: list[dict[str, float]] = []
    for s in many:
        numbers = methods.share_of_total(s).numbers
        values.append({n.key.removesuffix(":share"): n.value for n in numbers if n.unit == "%"})
    ranked = sorted(values[0], key=lambda k: -values[0][k])
    keep = ranked[:LARGEST] if len(ranked) > MOST_SERIES else ranked
    data = []
    for name, found in zip(_names(many), values, strict=True):
        shown = {k: found.get(k, 0.0) for k in keep}
        if rest := sum(v for k, v in found.items() if k not in keep):
            shown["Other"] = rest
        data += [{"t": k, "series": name, "value": v, "unit": "%"} for k, v in shown.items()]
    encoding: dict[str, Any] = {
        "y": {"field": "t", "type": "nominal", "title": None, "sort": None},
        "x": {"field": "value", "type": "quantitative", "title": "% of the total"},
        "color": _color(data),
        "yOffset": {"field": "series", "sort": None},
    }
    label = {"mark": {"type": "text", "align": "left", "dx": 4},
             "encoding": {**encoding, "color": {"value": "#52514e"},
                          "text": {"field": "value", "format": ".0f"}}}  # fmt: skip
    return {"data": {"values": data}, "width": 560, "height": {"step": 18},
            "layer": [{"mark": {"type": "bar"}, "encoding": encoding}, label]}  # fmt: skip


def spec(many: list[Series], kind: Kind) -> dict[str, Any]:
    if not many or not all(s.rows for s in many):
        raise ValueError("there are no rows to plot")
    if len(many) > MOST_SERIES:
        raise ValueError("a chart holds at most six series")
    if kind == "share":
        return _shares(many)
    if len({s.step for s in many}) > 1:
        raise ValueError("the selections need the same step")
    data = _lines(many)
    color, bucketed = _color(data), many[0].step != "raw"
    units = list(dict.fromkeys(p["unit"] for p in data))
    monthly = len(units) > 1 and kind == "line" and many[0].step == "month"
    if monthly and (found := _indexed(data)):
        return _one_index(*found, color)
    panels = [_panel([p for p in data if p["unit"] == u], u, kind, bucketed, color)
              for u in units]  # fmt: skip
    return panels[0] if len(panels) == 1 else {"vconcat": panels}


def points(chart: dict[str, Any]) -> list[Point]:
    """What the chart plots, which is also its data table."""
    return [p for panel in chart.get("vconcat", [chart]) for p in panel["data"]["values"]]


def caption(many: list[Series], chart: dict[str, Any], credits: list[str]) -> str:
    """Series, unit, period, gaps, averaging and source; also the chart's alternative text."""
    data = points(chart)
    periods = [_period(s) for s in many]
    text = [
        f"{', '.join(dict.fromkeys(p['series'] for p in data))} "
        f"in {', '.join(dict.fromkeys(p['unit'] for p in data))}",
        f"{min(a for a, _ in periods)} to {max(b for _, b in periods)}",
    ]
    if "layer" in chart:
        text.append("each part's share of the total energy")
    elif many[0].step != "raw":
        text.append(f"average per {many[0].step}")
    elif any(len(s.rows) / len(_parts(s)) > MOST_POINTS for s in many):
        text.append("shown as daily average")
    if "encoding" in chart and chart["encoding"]["y"]["field"] == "index":
        text.append(f"shown as an {chart['encoding']['y']['title']}, because the units differ")
    missing = sum(
        sum(_value(r) is None for r in s.rows) if s.step == "raw" else s.missing for s in many
    )
    text += [f"{missing} missing values"] if missing else []
    doubtful = sum(s.doubtful for s in many)
    text += [f"{doubtful} values marked doubtful by the source"] if doubtful else []
    for s in many:
        if s.reading:
            text += [n for n in (s.reading.sign, s.reading.note) if n]
    text += [f"Source: {c}" for c in credits if c]
    return "; ".join(dict.fromkeys(text)) + "."


class Chart(BaseModel):
    chart_id: str
    caption: str
    spec: dict[str, Any]


def make(conn: sqlite3.Connection, data_ids: list[str], kind: Kind) -> Chart:
    """Draw selections made with get_data and keep the chart under its own id."""
    loaded = [analysis.load_series(conn, data_id) for data_id in data_ids]
    many = [series for series, _ in loaded]
    chart = spec(many, kind)
    text = caption(many, chart, [chosen.credit for _, chosen in loaded])
    body = json.dumps([chart, text], sort_keys=True)
    made = Chart(chart_id="c" + hashlib.sha256(body.encode()).hexdigest()[:8],
                 caption=text, spec=chart)  # fmt: skip
    conn.execute("INSERT OR REPLACE INTO chart VALUES (?, ?)",
                 (made.chart_id, made.model_dump_json()))  # fmt: skip
    conn.commit()
    return made


def stored(conn: sqlite3.Connection, chart_id: str) -> Chart | None:
    found = conn.execute("SELECT body FROM chart WHERE id = ?", (chart_id,)).fetchone()
    return Chart.model_validate_json(found["body"]) if found else None


def table(chart: dict[str, Any], rows: int) -> str:
    """The first rows of the chart's data as text."""
    data = points(chart)
    lines = ["time or part | series | value | unit"]
    lines += [
        f"{p['t']} | {p['series']} | "
        f"{'no value' if p['value'] is None else format(p['value'], '.2f')} | {p['unit']}"
        for p in data[:rows]
    ]
    if len(data) > rows:
        lines.append(f"... {len(data) - rows} more rows; use analyse for figures")
    return "\n".join(lines)
