"""Run by hand with your own token: `python -m pytest -m live`. Nothing is saved."""

import pytest

from signal380 import entsoe_outages, sources

pytestmark = pytest.mark.live


def test_french_outages_of_one_day_name_chooz() -> None:
    source = sources.load_register()["entsoe_outages"]
    if not sources.is_set_up(source):
        pytest.skip("no ENTSO-E token")
    params = {**source.params, "biddingZone_Domain": "10YFR-RTE------C",
              "periodStart": "202612160000", "periodEnd": "202612170000"}  # fmt: skip
    raw = sources.fetch(source.id, params)
    assert raw.status == 200
    assert any("CHOOZ" in r["productionunitname"] for r in entsoe_outages.parse(raw.body))
