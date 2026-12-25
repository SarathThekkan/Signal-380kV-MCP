"""Stored series of sources other than Elia, downloaded when asked for. All values are made up."""

import io
import sqlite3
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import NOW, Get

from signal380 import analysis, catalogue, dataset
from signal380.sources import Raw, SourceError, record

GAS, POWER = "core:gas_price_europe", "core:day_ahead_price"


def workbook(
    months: int = 24, header: str = "Natural gas, Europe", unit: str = "($/mmbtu)"
) -> bytes:
    """A workbook shaped like the World Bank's monthly file, from January 2025."""

    def cell(ref: str, value: str | float) -> str:
        if isinstance(value, str):
            return f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>'
        return f'<c r="{ref}"><v>{value}</v></c>'

    lines = [
        [("A", "World Bank Commodity Price Data")],
        [("B", "Natural gas, US"), ("C", header)],
        [("B", "($/mmbtu)"), ("C", unit)],
    ]
    for i in range(months):
        month = f"{2025 + i // 12}M{i % 12 + 1:02d}"
        lines.append([("A", month), ("B", 1.0), ("C", 10.0 + i)])
    rows = "".join(
        f'<row r="{n}">{"".join(cell(f"{c}{n}", v) for c, v in line)}</row>'
        for n, line in enumerate(lines, start=1)
    )
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006/relationships"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{main}" xmlns:r="{office}"><sheets>'
            '<sheet name="Monthly Prices" sheetId="1" r:id="r1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{package}">'
            '<Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{main}"><sheetData>{rows}</sheetData></worksheet>',
        )
    return out.getvalue()


def prices(params: dict[str, str | int]) -> bytes:
    """A made-up day-ahead reply: one value per day of the asked period, the day of the month."""
    start = date.fromisoformat(f"{str(params['periodStart'])[:8]}") + timedelta(days=1)
    end = date.fromisoformat(f"{str(params['periodEnd'])[:8]}")
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    periods = "".join(
        f"<Period><timeInterval><start>{d - timedelta(days=1)}T23:00Z</start>"
        f"<end>{d}T23:00Z</end></timeInterval><resolution>PT60M</resolution>"
        f"<Point><position>1</position><price.amount>{d.month}</price.amount></Point></Period>"
        for d in days
    )
    return (
        f'<Publication_MarketDocument xmlns="urn:made-up"><TimeSeries>{periods}'
        "</TimeSeries></Publication_MarketDocument>"
    ).encode()


class Sources:
    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, str | int]]] = []
        self.failure: SourceError | None = None
        self.now = NOW
        self.body = workbook()

    def fetch(
        self,
        source_id: str,
        params: dict[str, str | int] | None = None,
        *,
        path: str = "",
        conn: sqlite3.Connection | None = None,
        raw_dir: Path = Path("data/raw"),
    ) -> Raw:
        self.asked.append((source_id, params or {}))
        if self.failure:
            raise self.failure
        body = self.body if source_id == "worldbank_gas" else prices(params or {})
        raw = Raw(source_id=source_id, url="https://example.org/test", body=body, status=200,
                  fetched_at=self.now.strftime("%Y-%m-%dT%H:%M:%SZ"))  # fmt: skip
        return record(conn, raw, raw_dir) if conn else raw


@pytest.fixture
def ask(get: Get, monkeypatch: pytest.MonkeyPatch) -> Get:
    monkeypatch.setenv("ENTSOE_TOKEN", "made-up")
    get.elia = Sources()  # type: ignore[assignment]
    return get


def test_gas_price_is_one_value_per_month(ask: Get) -> None:
    found = ask(GAS, "value", (date(2025, 3, 15), date(2026, 12, 25)), "month")
    rows = dataset.rows(ask.conn, found.data_id)
    assert (found.rows, found.missing, found.unit) == (22, 0, "USD/MMBtu")
    assert (rows[0]["bucket"], rows[0]["total"], rows[0]["count"]) == ("2025-03", 12.0, 1)
    assert found.credit.startswith("World Bank") and len(ask.elia.asked) == 1


def test_gas_price_has_no_finer_step(ask: Get) -> None:
    with pytest.raises(SourceError, match="step 'month'"):
        ask(GAS, "value", (date(2026, 1, 1), date(2026, 2, 1)))


def test_the_gas_file_is_downloaded_once_a_day(ask: Get) -> None:
    ask(GAS, "value", (date(2025, 1, 1), date(2025, 12, 31)), "month")
    ask.elia.now = NOW + timedelta(hours=23)
    ask(GAS, "value", (date(2026, 1, 1), date(2026, 12, 25)), "month")
    assert len(ask.elia.asked) == 1
    ask.elia.now = NOW + timedelta(hours=25)
    ask(GAS, "value", (date(2026, 1, 1), date(2026, 12, 25)), "month")
    assert len(ask.elia.asked) == 2


@pytest.mark.parametrize("body", [b"not a workbook", workbook(header="Coal"),
                                  workbook(unit="(EUR/MWh)")])  # fmt: skip
def test_a_changed_file_is_refused_not_guessed(ask: Get, body: bytes) -> None:
    ask.elia.body = body
    with pytest.raises(SourceError, match="bad_response"):
        ask(GAS, "value", (date(2026, 1, 1), date(2026, 2, 1)), "month")


def test_day_ahead_history_is_downloaded_per_year(ask: Get) -> None:
    period = (date(2024, 12, 1), date(2026, 12, 25))
    found = ask(POWER, "value", period, "month")
    rows = dataset.rows(ask.conn, found.data_id)
    assert [r["bucket"] for r in (rows[0], rows[-1])] == ["2024-12", "2026-12"]
    assert rows[0]["total"] / rows[0]["count"] == 12
    assert [p["periodStart"] for _, p in ask.elia.asked] == [
        "202411302300", "202412312300", "202512312300"]  # fmt: skip
    ask(POWER, "value", period, "month")
    assert len(ask.elia.asked) == 3


def test_a_month_with_hours_and_quarter_hours_is_averaged_by_time(
    ask: Get, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENTSOE_TOKEN", "")  # read what is stored
    ask.conn.execute("INSERT INTO fetch_log VALUES ('f', 'entsoe_load', 't', 'ok', '', '', '', 0)")
    ask.conn.executemany(
        "INSERT INTO market_value VALUES ('load_actual', ?, ?, ?, 'MW', 0, 0, 0, 'f')",
        [("2025-09-29T21:00:00Z", 60, 100.0)]
        + [(f"2025-09-29T22:{m:02d}:00Z", 15, 200.0) for m in (0, 15, 30, 45)],
    )
    ask.conn.commit()
    found = dataset.get_data(ask.conn, "core:load_actual", "value", {}, date(2025, 9, 1),
                             date(2025, 9, 30), "month", fetch=ask.elia.fetch,
                             raw_dir=ask.raw_dir, now=NOW)  # fmt: skip
    row = dataset.rows(ask.conn, found.data_id)[0]
    assert (row["total"] / row["count"], row["count"], row["minutes"]) == (150, 8, 15)


def test_stored_values_are_used_when_the_source_fails(ask: Get) -> None:
    ask(POWER, "value", (date(2026, 12, 1), date(2026, 12, 25)))
    ask.elia.now, ask.elia.failure = NOW + timedelta(hours=2), SourceError("timeout")
    found = ask(POWER, "value", (date(2026, 12, 1), date(2026, 12, 25)))
    assert found.rows == 25 * 24 and any("did not answer" in n for n in found.notes)
    with pytest.raises(SourceError, match="timeout"):
        ask(POWER, "value", (date(2025, 1, 1), date(2025, 1, 2)))


def test_the_two_monthly_prices_can_be_compared(ask: Get) -> None:
    period = (date(2025, 1, 1), date(2026, 12, 25))
    gas = ask(GAS, "value", period, "month")
    power = ask(POWER, "value", period, "month")
    result = analysis.analyse(ask.conn, "compare_series", [gas.data_id, power.data_id], {})
    numbers = {n.key: n for n in result.numbers}
    assert "correlation" in numbers and "This does not show a cause." in result.notes
    assert numbers["s1:average"].label == "Average, gas_price_europe"


def test_the_dates_of_the_gas_price_come_from_the_file(ask: Get, tmp_path: Path) -> None:
    first, last = catalogue.coverage(ask.conn, GAS, fetch=ask.elia.fetch, raw_dir=tmp_path)
    assert (first, last) == ("2024-12-31T23:00:00Z", "2026-11-30T23:00:00Z")


def test_a_gas_price_a_month_behind_still_covers_two_years(ask: Get, tmp_path: Path) -> None:
    def find(start: str) -> catalogue.Found:
        return catalogue.find(ask.conn, "gas price", None, date.fromisoformat(start),
                              date(2026, 12, 25), date(2026, 12, 25),
                              fetch=ask.elia.fetch, raw_dir=tmp_path)  # fmt: skip

    ask.elia.body = workbook(months=23)  # up to November 2026
    assert [h.dataset_id for h in find("2025-01-01").hits] == [GAS]
    assert find("2026-12-01").hits == []


def test_without_a_token_the_day_ahead_price_is_not_asked_for(
    ask: Get, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENTSOE_TOKEN", "")
    with pytest.raises(SourceError, match="free ENTSO-E token"):
        ask(POWER, "value", (date(2026, 12, 1), date(2026, 12, 2)))
    assert ask.elia.asked == []


def test_day_ahead_with_a_token_can_be_asked_back_to_2015(ask: Get, tmp_path: Path) -> None:
    first, last = catalogue.coverage(ask.conn, POWER, fetch=ask.elia.fetch, raw_dir=tmp_path)
    assert first == "2015-01-05" and last is not None and ask.elia.asked == []
