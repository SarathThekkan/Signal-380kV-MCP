"""ENTSO-E outages of power plants (a zip of XML documents), as rows messages.py reads."""

import io
import zipfile
from datetime import datetime, timedelta
from typing import Any
from xml.etree.ElementTree import Element  # nosec B405 - parsing is done by collect.xml_root

from signal380.collect import period_minutes, xml_root

MAX_DOCUMENTS = 200  # the most one reply holds
MAX_BYTES = 2_000_000  # of one unpacked document
WITHDRAWN = ("A09", "A13")  # docStatus: cancelled, withdrawn
UNIT = "production_RegisteredResource.pSRType.powerSystemResources"


def _text(node: Element, name: str) -> str:
    found = node.findtext("/".join(f"{{*}}{part}" for part in name.split("/")))
    if found is None:
        raise ValueError(f"unexpected reply: no {name}")
    return found.strip()


def _periods(period: Element) -> list[tuple[datetime, datetime, float]]:
    """Each point holds until the next one; the last until the end."""
    start = datetime.fromisoformat(_text(period, "timeInterval/start"))
    end = datetime.fromisoformat(_text(period, "timeInterval/end"))
    step = timedelta(minutes=period_minutes(_text(period, "resolution")))
    points = [
        (start + (int(_text(p, "position")) - 1) * step, float(_text(p, "quantity")))
        for p in period.iterfind("{*}Point")
    ]
    ends = [at for at, _ in points[1:]] + [end]
    return [(at, until, mw) for (at, mw), until in zip(points, ends, strict=True)]


def _rows(root: Element) -> list[dict[str, Any]]:
    reason = root.findtext("{*}Reason/{*}text") or root.findtext("{*}Reason/{*}code") or ""
    status = root.findtext("{*}docStatus/{*}value")
    common = {
        "mrid": _text(root, "mRID"),
        "version": int(_text(root, "revisionNumber")),
        "outagestatus": "Dismissed" if status in WITHDRAWN else "Active",
        "outagereason": reason,
        "lastupdated": _text(root, "createdDateTime"),
    }
    return [
        {
            **common,
            "type": "Forced" if _text(series, "businessType") == "A54" else "Planned",
            "productionunitname": _text(series, f"{UNIT}.name"),
            "technicalpmax": float(_text(series, f"{UNIT}.nominalP")),
            "availablepowerduringoutage": available,
            "startoutagetstime": start.isoformat(),
            "endoutagetstime": end.isoformat(),
        }
        for series in root.iterfind("{*}TimeSeries")
        for period in series.iterfind("{*}Available_Period")
        for start, end, available in _periods(period)
    ]


def _documents(body: bytes) -> list[bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            entries = archive.infolist()
            if len(entries) >= MAX_DOCUMENTS:
                raise ValueError("there may be more documents than one reply holds; ask less")
            if any(e.file_size > MAX_BYTES for e in entries):
                raise ValueError("a document is too large")
            return [archive.read(e) for e in entries]
    except zipfile.BadZipFile as exc:
        raise ValueError("unexpected reply: not a zip file") from exc


def parse(body: bytes) -> list[dict[str, Any]]:
    """Rows of every document in a reply; an empty list when there is no matching data."""
    if not body.startswith(b"PK"):
        root = xml_root(body)
        said = root.findtext("{*}Reason/{*}text") or ""
        if root.tag.endswith("}Acknowledgement_MarketDocument") and "No matching data" in said:
            return []
        raise ValueError("unexpected reply from ENTSO-E")
    return [row for text in _documents(body) for row in _rows(xml_root(text))]
