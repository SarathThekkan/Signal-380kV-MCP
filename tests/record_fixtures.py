"""Run by hand: saves real Elia replies for the tests. `python tests/record_fixtures.py catalogue`

Only Elia Open Data (CC BY 4.0) is recorded. ENTSO-E replies may not be published.
"""

import gzip
import json
import sys
from pathlib import Path

from signal380 import sources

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
    for dataset in pages:
        dates = [f["name"] for f in dataset["fields"] if f["type"] in ("date", "datetime")]
        if not dates:
            continue
        select = f"min({dates[0]}) as first,max({dates[0]}) as last"
        path = f"{dataset['dataset_id']}/records"
        raw = sources.fetch(SOURCE, {"select": select, "limit": 1}, path=path)
        found[dataset["dataset_id"]] = json.loads(raw.body)
    save("coverage", json.dumps(found, indent=0).encode())


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    {"catalogue": catalogue}[sys.argv[1]]()
