"""The checked meaning, unit and direction of each dataset (docs/readings.md)."""

import sqlite3
from pathlib import Path

import pytest
from conftest import Elia
from pydantic import ValidationError

from signal380 import catalogue
from signal380.readings import Reading, load_readings, unit_of

ROW = {"dataset": "ods026", "field": "physicalflowatborder", "kind": "power",
       "source_url": "https://example.org/", "checked_on": "2026-12-25"}  # fmt: skip


def write(path: Path, *rows: str) -> Path:
    path.write_text("version: 1\nreadings:\n" + "".join(rows), encoding="utf-8")
    return path


ONE = ("  - {dataset: ods001, field: totalload, kind: power, unit: MW,"
       " source_url: 'https://x/', checked_on: 2026-12-25}\n")  # fmt: skip


def test_a_dataset_and_field_twice_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="twice"):
        load_readings(write(tmp_path / "r.yaml", ONE, ONE))


@pytest.mark.parametrize("missing", ["message_id", "version", "status"])
def test_messages_need_id_version_and_status(missing: str) -> None:
    row = {**ROW, "kind": "messages", "field": None, "message_id": "mrid", "version": "version",
           "status": {"field": "outagestatus", "keep": "Active"}}  # fmt: skip
    Reading.model_validate(row)
    with pytest.raises(ValidationError, match="messages"):
        Reading.model_validate({k: v for k, v in row.items() if k != missing})


def test_power_is_only_accepted_in_mw() -> None:
    reading = Reading.model_validate(ROW)
    assert unit_of(reading, "MW") == "MW"
    for wrong in (None, "MWh"):
        with pytest.raises(ValueError, match="MW"):
            unit_of(reading, wrong)
    with pytest.raises(ValidationError, match="MW"):
        Reading.model_validate({**ROW, "unit": "GW"})


def test_the_rows_that_hold_the_total_are_filtered_unless_the_reader_asks_otherwise() -> None:
    solar = load_readings()[("ods209", "measured_upscaled")]
    assert solar.with_whole({}) == {"region": "Belgium", "gridconnectiontype": "Total"}
    assert solar.with_whole({"region": "Liege"}) == {
        "region": "Liege", "gridconnectiontype": "Total"
    }  # fmt: skip


def test_the_traps_of_docs_readings_are_in_the_file() -> None:
    readings = load_readings()
    flows = readings[("ods026", "physicalflowatborder")]
    assert (flows.positive_means, flows.split_by, flows.warn_above) == (
        "export",
        "controlarea",
        6000,
    )
    assert readings[("ods001", "totalload")].unit == "MW"
    assert readings[("ods201", "generatedpower")].split_by == "fueltypeentsoe"
    assert readings[("ods032", "measured")].whole == {"region": "Belgium"}
    assert readings[("ods134", "imbalanceprice")].quality_field == "qualitystatus"
    status = readings[("ods202", None)].status
    assert status is not None and (status.field, status.keep) == ("outagestatus", "Active")


def test_every_reading_names_a_dataset_and_field_that_exist_with_the_right_unit(
    conn: sqlite3.Connection, elia: Elia, tmp_path: Path
) -> None:
    catalogue.refresh(conn, fetch=elia.fetch, raw_dir=tmp_path)
    for (dataset_id, field), reading in load_readings().items():
        dataset = catalogue.load(conn, dataset_id)
        assert dataset is not None, dataset_id
        fields = {f.name: f for f in dataset.fields}
        wanted = [field, reading.split_by, reading.quality_field, reading.message_id,
                  reading.version, *reading.whole]  # fmt: skip
        assert all(name in fields for name in wanted if name), (dataset_id, field)
        if field:
            unit_of(reading, fields[field].unit)
