"""Stored results: every number has a ref that leads back to it."""

from typing import Any

import pytest
from conftest import Get
from test_dataset import DECEMBER, FLOW, Y2026

from signal380 import analysis
from signal380.sources import SourceError


def numbers(result: analysis.Result) -> dict[str, analysis.StoredNumber]:
    return {n.key: n for n in result.numbers}


def of(get: Get, method: str, *ids: str, **options: Any) -> analysis.Result:
    return analysis.analyse(get.conn, method, list(ids), options)


def test_france_2026_total(get: Get) -> None:
    raw = get("ods026", FLOW, Y2026, controlarea="France")
    months = get("ods026", FLOW, Y2026, "month")
    for found, prefix in (
        (numbers(of(get, "total", raw.data_id)), ""),
        (numbers(of(get, "total", months.data_id)), "France:"),
    ):
        got = [found[prefix + k].value for k in ("import", "export", "net")]
        assert got == pytest.approx([14.64, 1.19, 13.46], abs=0.01)
        assert found[prefix + "net"].unit == "TWh" and "to Belgium" in found[prefix + "net"].label


def test_ref_points_to_one_number(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    result = of(get, "summary", chosen.data_id)
    again = of(get, "summary", chosen.data_id)
    first = result.numbers[0]
    assert again.result_id == result.result_id and first.ref == f"res:{result.result_id}:average"
    stored = analysis.number(get.conn, first.ref)
    assert stored is not None and stored.value == first.value
    assert analysis.number(get.conn, "res:00000000:average") is None


def test_spike_7_december(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    highest = numbers(of(get, "summary", chosen.data_id))["highest"]
    assert (highest.value, highest.doubtful) == (14400, 1)
    assert highest.start == "2026-12-07T16:00:00Z"  # 17:00 in Brussels


def test_unknown_method_lists_the_known_ones(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    with pytest.raises(ValueError, match="summary, total"):
        of(get, "guess", chosen.data_id)
    with pytest.raises(SourceError, match="unknown data_id"):
        of(get, "total", "dnothing")
