"""The five rules: pure functions of a series (oldest first); thresholds come from rules.yaml.
A rule that cannot judge returns a skip reason. Simulated rows are never baseline or flagged."""

import hashlib
from collections import defaultdict
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from statistics import mean, median, stdev
from typing import Any, cast
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, Field

from signal380.sources import REGISTER

RULES_FILE = REGISTER.parent / "rules.yaml"
WEEK = timedelta(weeks=1)
BRUSSELS = ZoneInfo("Europe/Brussels")


def midnight(day: date) -> datetime:
    return datetime.combine(day, time(), BRUSSELS).astimezone(UTC)


def text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text)


class Point(BaseModel):
    ts: str
    value: float
    is_simulated: bool = False
    fetch_id: str = ""


class Event(BaseModel):
    rule: str
    start_ts: str
    end_ts: str
    peak_ts: str = Field(default="", exclude=True)  # not stored: market_event has no column
    peak_value: float
    reference_value: float
    deviation: float  # peak_value - reference_value
    baseline_n: int = 0  # values behind the reference (periods; weeks for unusual_value)
    deviation_mad: float | None = None  # deviation as a multiple of MAD (price_spike), for filters
    fetch_id: str = ""  # fetch of the peak value
    series: str = ""
    rules_version: str = ""
    id: str = ""


class Detection(BaseModel):
    events: list[Event] = []
    skipped: str | None = None  # why the rule could not judge, when it judged nothing


def config() -> dict[str, Any]:
    """rules.yaml as a dict."""
    return cast(dict[str, Any], yaml.safe_load(RULES_FILE.read_text(encoding="utf-8")))


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _flag(rule: str, point: Point, ref: float, n: int, mad: float = 0.0) -> Event:
    """A one-period event; `mad` > 0 also gives the deviation as a multiple of MAD."""
    dev = point.value - ref
    return Event(rule=rule, start_ts=point.ts, end_ts=point.ts, peak_ts=point.ts,
                 peak_value=point.value,
                 reference_value=ref, deviation=dev, baseline_n=n, fetch_id=point.fetch_id,
                 deviation_mad=dev / mad if mad else None)  # fmt: skip


def _merge(flags: list[tuple[int, Event]], step: int) -> list[Event]:
    """Flags at most `step` positions apart become one event; its peak is the largest deviation."""
    events: list[Event] = []
    last = -step - 1
    for pos, flag in flags:
        if events and pos - last <= step:
            top = max(events[-1], flag, key=lambda e: abs(e.deviation))
            events[-1] = top.model_copy(
                update={"start_ts": events[-1].start_ts, "end_ts": flag.end_ts}
            )
        else:
            events.append(flag)
        last = pos
    return events


def _baselines(
    real: list[float | None], window: int, need: int
) -> Iterator[tuple[int, float, float, int]]:
    """(position, median, MAD, count) of the real values in the window before each position."""
    for i in range(len(real)):
        history = [v for v in real[max(0, i - window) : i] if v is not None]
        if len(history) >= need:
            ref = median(history)
            yield i, ref, median(abs(v - ref) for v in history), len(history)


def band(
    rows: list[tuple[str, float | None, bool]], floor: float, multiple: float,
    cfg: dict[str, Any], resolution_min: int = 15,
) -> dict[datetime, tuple[float, float]]:  # fmt: skip
    """The spike rule's normal range per period from (ts, value, simulated) rows, oldest first:
    a value outside median +/- max(floor, multiple x MAD) is a spike."""
    window = int(cfg["system"]["spike_window_h"]) * 60 // resolution_min
    need = int(cfg["system"]["spike_min_history_periods"])
    real = [None if simulated else value for _, value, simulated in rows]
    found = {}
    for i, ref, mad, _ in _baselines(real, window, need):
        half = max(floor, multiple * mad)
        found[datetime.fromisoformat(rows[i][0])] = (ref - half, ref + half)
    return found


def _price_spike(
    points: list[Point], cfg: dict[str, Any], resolution_min: int = 15, **_: Any
) -> Detection:
    """Judged at the most sensitive allowed floor and multiple (the minimum of each user range);
    each user's own floor and multiple then filter the events (settings.py)."""
    allowed, system = cfg["user_settings"], cfg["system"]
    floor = float(allowed["price_spike.floor"]["min"])
    multiple = float(allowed["price_spike.multiple"]["min"])
    window = int(system["spike_window_h"]) * 60 // resolution_min
    need = int(system["spike_min_history_periods"])
    real = [None if p.is_simulated else p.value for p in points]
    flags: list[tuple[int, Event]] = []
    evaluated = 0
    for i, ref, mad, count in _baselines(real, window, need):
        point = points[i]
        if real[i] is None:
            continue
        evaluated += 1
        if abs(point.value - ref) > max(floor, multiple * mad):
            flags.append((i, _flag("price_spike", point, ref, count, mad)))
    why = None if evaluated else f"fewer than {need} earlier real periods"
    return Detection(events=_merge(flags, 1), skipped=why)


def _negative_price(points: list[Point], cfg: dict[str, Any], **_: Any) -> Detection:
    flags = [(i, _flag("negative_price", p, 0.0, 0)) for i, p in enumerate(points)
             if p.value < 0 and not p.is_simulated]  # fmt: skip
    return Detection(
        events=_merge(flags, int(cfg["rules"]["negative_price"]["close_after_periods"]))
    )


def _unusual_value(points: list[Point], cfg: dict[str, Any], **_: Any) -> Detection:
    """z-score against the same Brussels weekday and hour of earlier weeks (all its quarter-hours);
    `baseline_n` is the number of weeks the baseline covers."""
    system, z_limit = cfg["system"], float(cfg["rules"]["unusual_value"]["z"])
    weeks, min_weeks = int(system["baseline_weeks"]), int(system["baseline_min_weeks"])
    slots: defaultdict[tuple[int, int], list[tuple[datetime, float]]] = defaultdict(list)
    flags: list[tuple[int, Event]] = []
    evaluated = 0
    for i, point in enumerate(points):
        if point.is_simulated:
            continue
        when = datetime.fromisoformat(point.ts)
        local = when.astimezone(BRUSSELS)
        past = slots[(local.weekday(), local.hour)]
        base = [(k, v) for t, v in past if 1 <= (k := round((when - t) / WEEK)) <= weeks]
        values, covered = [v for _, v in base], len({k for k, _ in base})
        if covered >= min_weeks and len(values) > 1 and stdev(values) > 0:
            evaluated += 1
            if abs(point.value - mean(values)) / stdev(values) > z_limit:
                flags.append((i, _flag("unusual_value", point, mean(values), covered)))
        past.append((when, point.value))
    why = f"no baseline of {min_weeks} real weeks for the same hour of the week, or it is flat"
    return Detection(events=_merge(flags, 1), skipped=None if evaluated else why)


def _data_gap(
    points: list[Point], cfg: dict[str, Any], resolution_min: int = 15, **_: Any
) -> Detection:
    period = timedelta(minutes=resolution_min)
    longest = int(cfg["rules"]["data_gap"]["max_missing_periods"])
    events = []
    for a, b in pairwise(points):
        ta, tb = datetime.fromisoformat(a.ts), datetime.fromisoformat(b.ts)
        if (missing := round((tb - ta) / period) - 1) > longest:
            start, end = _iso(ta + period), _iso(tb - period)
            events.append(Event(rule="data_gap", start_ts=start, end_ts=end, peak_value=missing,
                                reference_value=0, deviation=missing))  # fmt: skip
    return Detection(events=events, skipped=None if len(points) > 1 else "fewer than 2 points")


def _stale_source(
    points: list[Point], cfg: dict[str, Any], *, now: str | None = None,
    refresh_min: int | None = None, **_: Any,
) -> Detection:  # fmt: skip
    """`points` are the times of successful fetches of one source."""
    if refresh_min is None or now is None:
        return Detection(skipped="no refresh interval or no current time given")
    last = datetime.fromisoformat(points[-1].ts)
    age = (datetime.fromisoformat(now) - last) / timedelta(minutes=1)
    limit = float(cfg["rules"]["stale_source"]["refresh_factor"]) * refresh_min
    if age <= limit:
        return Detection()
    event = Event(rule="stale_source", start_ts=points[-1].ts, end_ts=now, peak_value=age,
                  reference_value=limit, deviation=age - limit)  # fmt: skip
    return Detection(events=[event])


RULES: dict[str, Callable[..., Detection]] = {
    "price_spike": _price_spike,
    "negative_price": _negative_price,
    "unusual_value": _unusual_value,
    "data_gap": _data_gap,
    "stale_source": _stale_source,
}


def _event_id(series_id: str, rule: str, start_ts: str, version: str) -> str:
    return (
        "ev-" + hashlib.sha256(f"{series_id}|{rule}|{start_ts}|{version}".encode()).hexdigest()[:12]
    )


def detect(rule_id: str, series: list[Point], series_id: str = "", **context: Any) -> Detection:
    """Run one rule over a series sorted oldest first. `context`: resolution_min (default 15),
    now and refresh_min (stale_source). Each event
    gets an id from series, rule, start and rules version, so storing it again changes nothing."""
    if rule_id not in RULES:
        raise ValueError(f"unknown rule: {rule_id}")
    if not series:
        return Detection(skipped="no data")
    cfg = config()
    version, found = str(cfg["version"]), RULES[rule_id](series, cfg, **context)
    stamp = {"series": series_id, "rules_version": version}
    events = [
        e.model_copy(update={**stamp, "id": _event_id(series_id, rule_id, e.start_ts, version)})
        for e in found.events
    ]
    return found.model_copy(update={"events": events})
