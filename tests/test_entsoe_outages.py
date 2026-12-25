"""ENTSO-E outage replies. Every sample here is made up: real replies may not be published."""

import io
import zipfile
from datetime import UTC, datetime

import pytest

from signal380 import entsoe_outages, messages
from signal380.readings import load_readings

PLANTS = load_readings()[("ods202", None)]

POINT = "<Point><position>{}</position><quantity>{}</quantity></Point>"


def document(
    message: str = "made-up-1",
    version: int = 1,
    business: str = "A53",
    status: str = "",
    points: str = POINT.format(1, 0),
) -> str:
    withdrawn = f"<docStatus><value>{status}</value></docStatus>" if status else ""
    unit = "production_RegisteredResource.pSRType.powerSystemResources"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Unavailability_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-6:outagedocument:3:0">
<mRID>{message}</mRID><revisionNumber>{version}</revisionNumber>
<createdDateTime>2026-03-01T08:00:00Z</createdDateTime>{withdrawn}
<TimeSeries><businessType>{business}</businessType>
<{unit}.name>SAMPLE 1</{unit}.name><{unit}.nominalP unit="MAW">100.0</{unit}.nominalP>
<Available_Period><timeInterval><start>2026-03-02T00:00Z</start><end>2026-03-02T06:00Z</end>
</timeInterval><resolution>PT60M</resolution>{points}</Available_Period></TimeSeries>
<Reason><code>B19</code></Reason></Unavailability_MarketDocument>"""


def packed(*documents: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for index, text in enumerate(documents):
            archive.writestr(f"{index}.xml", text)
    return buffer.getvalue()


def test_a_document_becomes_outage_rows_the_message_code_reads() -> None:
    rows = entsoe_outages.parse(packed(document()))
    [found] = messages.outages(rows, PLANTS)
    assert (found.unit, found.capacity_mw, found.available_mw) == ("SAMPLE 1", 100, 0)
    assert (found.start, found.end) == ("2026-03-02T00:00:00Z", "2026-03-02T06:00:00Z")
    assert (found.planned, found.reason) == (True, "B19")
    start, end = datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 3, tzinfo=UTC)
    assert messages.lost_mwh(found, start, end) == 600


def test_each_point_lasts_until_the_next_one() -> None:
    points = POINT.format(1, 0) + POINT.format(3, 40)
    rows = entsoe_outages.parse(packed(document(points=points)))
    assert [(r["startoutagetstime"][11:16], r["endoutagetstime"][11:16],
             r["availablepowerduringoutage"]) for r in rows] == [
        ("00:00", "02:00", 0), ("02:00", "06:00", 40)
    ]  # fmt: skip


def test_forced_and_withdrawn_messages() -> None:
    forced = entsoe_outages.parse(packed(document(business="A54")))
    assert forced[0]["type"] == "Forced"
    gone = entsoe_outages.parse(packed(document(), document(version=2, status="A09")))
    assert messages.outages(gone, PLANTS) == []


def test_no_matching_data_is_an_empty_list() -> None:
    reply = (b'<?xml version="1.0"?><Acknowledgement_MarketDocument xmlns="x"><Reason>'
             b"<code>999</code><text>No matching data found</text></Reason>"
             b"</Acknowledgement_MarketDocument>")  # fmt: skip
    assert entsoe_outages.parse(reply) == []


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (b"<html>busy</html>", "unexpected reply"),
        (b"PK\x03\x04 broken", "unexpected reply"),
        (packed(*[document()] * 200), "may be more"),
        (packed("x" * 2_000_001), "too large"),
        (packed("<!DOCTYPE a><a/>"), "DTD"),
    ],
)
def test_bad_replies_are_refused(body: bytes, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        entsoe_outages.parse(body)
