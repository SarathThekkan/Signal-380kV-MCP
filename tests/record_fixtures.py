"""Run by hand: saves real Elia replies for the tests. `python tests/record_fixtures.py catalogue`

Only Elia Open Data (CC BY 4.0) is recorded. ENTSO-E replies may not be published.
"""

import gzip
import json
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from querylog import name as query_name

from signal380 import catalogue as datasets
from signal380 import dataset, db, sources

OUT = Path(__file__).parent / "fixtures" / "mcp"
SOURCE = "elia_od_catalogue"


def save(name: str, body: bytes) -> None:
    """Write one gzip file; the fixed time stamp keeps an unchanged reply unchanged in git."""
    (OUT / f"{name}.json.gz").write_bytes(gzip.compress(body, mtime=0))
    print(f"{name}: {len(body):,} bytes")


def catalogue() -> None:
    """The two catalogue pages, and the first and last time in every dataset."""
    pages = []
    for offset in (0, 100):
        raw = sources.fetch(SOURCE, {"limit": 100, "offset": offset})
        save(f"catalogue_{offset}", raw.body)
        pages += json.loads(raw.body)["results"]
    found = {}
    for entry in pages:
        dates = [f["name"] for f in entry["fields"] if f["type"] in ("date", "datetime")]
        if not dates:
            continue
        select = f"min({dates[0]}) as first,max({dates[0]}) as last"
        path = f"{entry['dataset_id']}/records"
        raw = sources.fetch(SOURCE, {"select": select, "limit": 1}, path=path)
        found[entry["dataset_id"]] = json.loads(raw.body)
    save("coverage", json.dumps(found, indent=0).encode())


def queries() -> None:
    """The replies of the downloads the tests make, by running get_data itself."""

    def fetch(source_id: str, params: Any = None, *, path: str = "", **io: Any) -> sources.Raw:
        raw = sources.fetch(source_id, params, path=path, **io)
        if path.endswith("/exports/json"):
            save(query_name(path, params), raw.body)
        return raw

    with tempfile.TemporaryDirectory() as folder:
        conn = db.connect(Path(folder) / "record.db")
        datasets.refresh(conn, raw_dir=Path(folder))

        def get(dataset_id: str, field: str, first: date, last: date, step: dataset.Step = "raw",
                **filters: str) -> None:  # fmt: skip
            dataset.get_data(conn, dataset_id, field, filters, first, last, step,
                             fetch=fetch, raw_dir=Path(folder))  # fmt: skip

        for year in (2025, 2026):
            first, last = date(year, 1, 1), date(year, 12, 23)
            for country in ("France", "UnitedKingdom"):
                get("ods026", "physicalflowatborder", first, last, controlarea=country)
            get("ods201", "generatedpower", first, last, "month")
            get("ods026", "physicalflowatborder", first, last, "month")
            get("ods201", "generatedpower", first, last, "month", fueltypeentsoe="Nuclear")
        get(
            "ods026",
            "physicalflowatborder",
            date(2026, 1, 1),
            date(2026, 12, 23),
            "month",
            controlarea="France",
        )
        get("ods134", "imbalanceprice", date(2026, 12, 1), date(2026, 12, 23))
        get("ods134", "imbalanceprice", date(2024, 5, 22), date(2026, 12, 23), "month")
        conn.close()


def messages() -> None:
    """All outage messages of the nuclear units, every version."""
    units = "productionunitname like 'DOEL' or productionunitname like 'TIHANGE'"
    raw = sources.fetch(SOURCE, {"where": units, "limit": -1}, path="ods202/exports/json")
    save("ods202_nuclear", raw.body)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    {"catalogue": catalogue, "queries": queries, "messages": messages}[sys.argv[1]]()
