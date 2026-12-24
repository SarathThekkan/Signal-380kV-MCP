"""Charts drawn by code from tool rows (Vega-Lite): every plotted value is a row's value."""

from datetime import datetime, timedelta
from typing import Any

import vl_convert

from signal380.rules import BRUSSELS, band, config
from signal380.settings import UserSettings

VL = "6.4"
BLUE, RED, SHADE = "#2a78d6", "#d03b3b", "#eda100"
CATEGORIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300"]  # fixed order
KINDS = ("price", "volumes", "price_grid")
Row = dict[str, Any]


def _stamp(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _label(t: datetime) -> str:
    """Brussels wall time with its zone, so the repeated October hour has two labels."""
    local = t.astimezone(BRUSSELS)
    return f"{local:%d %b %H:%M} {local.tzname()}"


def _timeline(rows: list[Row]) -> list[datetime]:
    """Every period from the first row to the last, so a missing one is a visible gap."""
    seen = sorted({_stamp(r["ts"]) for r in rows})
    step = timedelta(minutes=int(rows[0].get("resolution_min", 15)))
    count = int((seen[-1] - seen[0]) / step) + 1
    return sorted({*seen, *(seen[0] + i * step for i in range(count))})


def _points(rows: list[Row], times: list[datetime]) -> list[Row]:
    at = {_stamp(r["ts"]): r for r in rows}
    return [
        {
            "t": _label(t),
            "value": at.get(t, {}).get("value"),
            "provisional": bool(at.get(t, {}).get("provisional", False)),
        }
        for t in times
    ]


def _price_data(
    rows: list[Row], times: list[datetime], events: list[Row], history: list[Row],
    reader: UserSettings,
) -> list[Row]:  # fmt: skip
    """Points with the spike rule's normal range and, inside an event, the value to mark."""
    ordered = sorted([*history, *rows], key=lambda r: _stamp(r["ts"]))
    ranges = band([(r["ts"], r["value"], bool(r.get("is_simulated"))) for r in ordered],
                  reader.floor, reader.multiple, config())  # fmt: skip
    spans = [(_stamp(e["ts"]), _stamp(e["end_ts"])) for e in events]
    data = _points(rows, times)
    for t, point in zip(times, data, strict=True):
        low, high = ranges.get(t, (None, None))
        value = point["value"]
        inside = value is not None and low is not None and low <= value <= high
        marked = not inside and any(a <= t <= b for a, b in spans)
        point.update(low=low, high=high, event=point["value"] if marked else None)
    return data


def _x(times: list[datetime]) -> Row:
    return {"field": "t", "type": "ordinal", "title": "Time (Europe/Brussels)",
            "scale": {"domain": [_label(t) for t in times], "paddingInner": 0},
            "axis": {"labelOverlap": True, "labelAngle": -45}}  # fmt: skip


def _y(unit: str, field: str = "value") -> Row:
    return {"field": field, "type": "quantitative", "title": unit}


def _line(color: str = BLUE) -> Row:
    return {"type": "line", "color": color, "strokeWidth": 2,
            "invalid": "break-paths-show-path-domains"}  # fmt: skip


def _price_panel(data: list[Row], times: list[datetime], unit: str) -> Row:
    x = _x(times)
    shade = {"mark": {"type": "rect", "color": SHADE, "opacity": 0.2},
             "transform": [{"filter": "datum.provisional"}], "encoding": {"x": x}}  # fmt: skip
    normal = {"mark": {"type": "area", "color": BLUE, "opacity": 0.15},
              "encoding": {"x": x, "y": _y(unit, "low"), "y2": {"field": "high"}}}  # fmt: skip
    line = {"mark": _line(), "encoding": {"x": x, "y": _y(unit)}}
    marks = {"mark": {"type": "point", "color": RED, "shape": "triangle-up", "filled": True,
                      "size": 80}, "encoding": {"x": x, "y": _y(unit, "event")}}  # fmt: skip
    return {"data": {"values": data}, "width": 640, "height": 240,
            "title": {"text": "Price", "subtitle": "Band: normal range. Triangles: spike. "
                      "Shaded: provisional."}, "layer": [shade, normal, line, marks]}  # fmt: skip


def _series(rows: list[Row]) -> list[str]:
    return sorted({r["series"] for r in rows})


def spec(
    kind: str,
    rows: list[Row],
    *,
    events: list[Row] | None = None,
    history: list[Row] | None = None,
    reader: UserSettings | None = None,
) -> Row:
    """`rows` are tool rows of the plotted period; `history` the rows before it that the normal
    range needs; `events` the market_events rows to mark."""
    if kind not in KINDS or not rows:
        raise ValueError(f"unknown chart kind or no rows: {kind}")
    price = [r for r in rows if r["series"] == "imbalance_price"] if kind == "price_grid" else rows
    other = [r for r in rows if r not in price]
    times = _timeline(rows)
    if kind == "volumes":
        data = [{"t": _label(_stamp(r["ts"])), "series": r["series"], "value": r["value"],
                 "provisional": r["provisional"]} for r in rows]  # fmt: skip
        color = {"field": "series", "type": "nominal",
                 "scale": {"domain": _series(rows), "range": CATEGORIES}}  # fmt: skip
        return {"data": {"values": data}, "width": 640, "height": 240, "mark": {"type": "bar"},
                "encoding": {"x": _x(times), "y": _y(rows[0]["unit"]), "color": color}}  # fmt: skip
    if len(_series(price)) != 1 or (kind == "price_grid" and len(_series(other)) != 1):
        raise ValueError(f"{kind} needs one price series and, for the grid, one grid series")
    data = _price_data(price, times, events or [], history or [], reader or UserSettings())
    top = _price_panel(data, times, price[0]["unit"])
    if kind == "price":
        return top
    bottom = {"data": {"values": _points(other, times)}, "width": 640, "height": 160,
              "title": other[0]["series"], "mark": _line(CATEGORIES[1]),
              "encoding": {"x": _x(times), "y": _y(other[0]["unit"])}}  # fmt: skip
    return {"vconcat": [top, bottom]}


def svg(chart: Row) -> str:
    return str(vl_convert.vegalite_to_svg(chart, vl_version=VL, allowed_base_urls=[]))


def png(chart: Row) -> bytes:
    """The static image for email; no data is ever fetched from outside."""
    return bytes(vl_convert.vegalite_to_png(chart, vl_version=VL, scale=2, allowed_base_urls=[]))


def caption(rows: list[Row]) -> str:
    """Series, unit, period, fetch time and labels, with the key numbers (also the alt text)."""
    times = _timeline(rows)
    start, end = (t.astimezone(BRUSSELS) for t in (times[0], times[-1]))
    fetched = _stamp(max(r["fetched_at"] for r in rows)).astimezone(BRUSSELS)
    values = [r["value"] for r in rows if r["value"] is not None]
    parts = [
        f"{', '.join(_series(rows))} in {', '.join(sorted({r['unit'] for r in rows}))}",
        f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} {end.tzname()}",
        f"fetched {fetched:%Y-%m-%d %H:%M} {fetched.tzname()}",
        f"min {min(values)}, max {max(values)}" if values else "no values",
    ]
    missing = len(times) * len(_series(rows)) - len(values)
    parts += [f"{missing} missing periods shown as gaps"] if missing else []
    parts += ["includes provisional values"] if any(r["provisional"] for r in rows) else []
    parts += ["includes simulated values"] if any(r.get("is_simulated") for r in rows) else []
    return "; ".join(parts) + "."
