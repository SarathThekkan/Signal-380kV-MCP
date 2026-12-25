"""Outage messages: the latest version that is still active, and the outages they add up to."""

import itertools
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from signal380.readings import Reading

Period = tuple[datetime, datetime, float]  # from, to, MW lost


class Outage(BaseModel):
    unit: str
    start: str
    end: str
    capacity_mw: float
    available_mw: float
    planned: bool
    reason: str
    message_ids: list[str]
    updated: str
    parts: list[Period] = []  # the times with lost power, ramps included


def current(rows: list[dict[str, Any]], reading: Reading) -> list[dict[str, Any]]:
    """The rows of each message's highest version that are still active."""
    if reading.status is None or not (reading.message_id and reading.version):
        raise ValueError(f"{reading.dataset} holds no messages")
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in rows:
        message = row.get(reading.message_id)
        key = (message,) if message else (None, *(row.get(n) for n in reading.same_message))
        groups.setdefault(key, []).append(row)
    found = []
    for key, mine in groups.items():
        latest = max(int(r.get(reading.version) or 0) for r in mine)
        mine = [r for r in mine if int(r.get(reading.version) or 0) == latest]
        active = [r for r in mine if r.get(reading.status.field) == reading.status.keep]
        if key[0] is None:  # no version to go by: a cancellation cancels, and repeats count once
            active = active[:1] if len(active) == len(mine) else []
        found += active
    return found


def above_maximum(rows: list[dict[str, Any]]) -> int:
    """Rows that give more available power than the unit has; no power is lost there."""
    return sum(r["availablepowerduringoutage"] > r["technicalpmax"] for r in rows)


def _time(row: dict[str, Any], name: str) -> datetime:
    return datetime.fromisoformat(row[name]).astimezone(UTC)


def _text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _joined(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Rows grouped where their times touch or overlap."""
    groups: list[list[dict[str, Any]]] = []
    end = None
    for row in sorted(rows, key=lambda r: _time(r, "startoutagetstime")):
        if end is not None and _time(row, "startoutagetstime") <= end:
            groups[-1].append(row)
            end = max(end, _time(row, "endoutagetstime"))
        else:
            groups.append([row])
            end = _time(row, "endoutagetstime")
    return groups


def _periods(rows: list[dict[str, Any]]) -> list[Period]:
    """Lost power over time; where messages overlap, the largest loss counts once."""
    spans = [
        (_time(r, "startoutagetstime"), _time(r, "endoutagetstime"),
         max(0.0, r["technicalpmax"] - r["availablepowerduringoutage"]))
        for r in rows
    ]  # fmt: skip
    edges = sorted({t for start, end, _ in spans for t in (start, end)})
    found = []
    for low, high in itertools.pairwise(edges):
        lost = max((mw for start, end, mw in spans if start <= low and end >= high), default=0.0)
        if lost:
            found.append((low, high, lost))
    return found


def _outage(core: list[dict[str, Any]], ramps: list[dict[str, Any]]) -> Outage:
    rows = core + ramps
    return Outage(
        unit=core[0]["productionunitname"],
        start=_text(min(_time(r, "startoutagetstime") for r in core)),
        end=_text(max(_time(r, "endoutagetstime") for r in core)),
        capacity_mw=max(r["technicalpmax"] for r in core),
        available_mw=min(r["availablepowerduringoutage"] for r in core),
        planned=all(r["type"] == "Planned" for r in core),
        reason="; ".join(dict.fromkeys(r["outagereason"] or "" for r in core)),
        message_ids=sorted({r["mrid"] for r in rows}),
        updated=max(r["lastupdated"] for r in rows),
        parts=_periods(rows),
    )


def _overlapped(rows: list[dict[str, Any]], full: list[list[dict[str, Any]]]) -> int | None:
    """The full outage that a message's rows run into, if any."""
    for row in rows:
        for index, group in enumerate(full):
            low = min(_time(r, "startoutagetstime") for r in group)
            high = max(_time(r, "endoutagetstime") for r in group)
            if row["mrid"] in {r["mrid"] for r in group} or (
                _time(row, "startoutagetstime") <= high and _time(row, "endoutagetstime") >= low
            ):
                return index
    return None


def _of_unit(rows: list[dict[str, Any]]) -> list[Outage]:
    """Full outages joined; reduced power of the same message or time goes with them; the other
    messages are reductions of their own."""
    full = _joined([r for r in rows if r["availablepowerduringoutage"] == 0])
    reduced: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["availablepowerduringoutage"] != 0:
            reduced.setdefault(row["mrid"], []).append(row)
    ramps: list[list[dict[str, Any]]] = [[] for _ in full]
    alone = []
    for mine in reduced.values():
        index = _overlapped(mine, full)
        if index is None:
            alone.append(_outage(mine, []))
        else:
            ramps[index] += mine
    return [_outage(group, extra) for group, extra in zip(full, ramps, strict=True)] + alone


def outages(rows: list[dict[str, Any]], reading: Reading) -> list[Outage]:
    """Outages of power plants, per unit and in time order."""
    units: dict[str, list[dict[str, Any]]] = {}
    for row in current(rows, reading):
        units.setdefault(row["productionunitname"], []).append(row)
    found = [o for unit in sorted(units) for o in _of_unit(units[unit])]
    return sorted(found, key=lambda o: (o.unit, o.start))


def lost_mwh(outage: Outage, start: datetime, end: datetime) -> float:
    """Energy not produced between two times."""
    seconds = sum(
        max(0.0, (min(b, end) - max(a, start)).total_seconds()) * mw for a, b, mw in outage.parts
    )
    return seconds / 3600
