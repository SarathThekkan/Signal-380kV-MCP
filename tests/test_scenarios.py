"""What-if answers: a condition, a largest size and where the assumption comes from."""

from datetime import date
from typing import Any

import pytest
from test_influence import plants

from signal380 import analysis, scenarios

TODAY = date(2026, 12, 24)
Y2027 = (date(2027, 1, 1), date(2027, 12, 31))
STOPS = ("DOEL 4", "TIHANGE 3")


def stop_ids() -> list[str]:
    """The planned maintenance of 2027, from the recorded messages."""
    found = analysis.messages_of_plants(None, plants)
    return sorted(
        {
            r["mrid"]
            for r in found
            if r["productionunitname"] in STOPS
            and r["startoutagetstime"].startswith("2027")
            and r["outagestatus"] == "Active"
        }
    )


def ask(conn: Any, *assumptions: dict[str, Any], target: str = "net_import",
        period: tuple[date, date] = Y2027) -> scenarios.Scenario:  # fmt: skip
    listed = [scenarios.Assumption.model_validate(a) for a in assumptions]
    return scenarios.scenario(conn, target, *period, listed, TODAY, fetch=plants)  # type: ignore[arg-type]


OWN = {"name": "a new plant runs", "change": "more_generation", "origin": "user", "mwh": 1e6}
BCG = {"name": "data centres grow", "change": "more_demand", "origin": "published",
       "outlook_id": "datacentre_demand_2035"}  # fmt: skip


def test_cancelled_reactor_stop_2027(conn: Any) -> None:
    cancel = {"name": "the 2027 stops are cancelled", "change": "more_generation",
              "origin": "planned", "message_ids": stop_ids()}  # fmt: skip
    effect = ask(conn, cancel).effects[0]
    assert effect.at_most.value == pytest.approx(10.5, abs=0.1) and effect.at_most.unit == "TWh"
    assert "fall" in effect.sentence
    stored = analysis.number(conn, effect.at_most.ref)
    assert stored is not None and stored.label == effect.sentence


def test_repeated_stop_changes_little(conn: Any) -> None:
    stop = {"name": "the 2027 stops happen", "change": "less_generation",
            "origin": "planned", "message_ids": stop_ids()}  # fmt: skip
    effect = ask(conn, stop).effects[0]
    value = effect.at_most.value / (1000 if effect.at_most.unit == "GWh" else 1)
    assert value < 1
    assert any("year earlier" in w for w in effect.warnings)


@pytest.mark.parametrize(
    "bad",
    [
        {"origin": "planned"},
        {"origin": "published"},
        {"origin": "trend"},
        {"origin": "user"},
        {"origin": "user", "mwh": 5, "outlook_id": "x"},
        {"mwh": 5},
    ],
)
def test_origin_without_its_evidence_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        scenarios.Assumption.model_validate({"name": "x", "change": "more_demand", **bad})


def test_unknown_evidence_is_refused(conn: Any) -> None:
    for bad, words in (
        ({**BCG, "outlook_id": "none"}, "known: datacentre"),
        ({**OWN, "origin": "planned", "mwh": None, "message_ids": ["no"]}, "no outage message"),
        ({**OWN, "origin": "trend", "mwh": None, "ref": "res:00000000:x"}, "difference"),
    ):
        with pytest.raises(ValueError, match=words):
            ask(conn, bad)


def test_user_assumption_is_labelled(conn: Any) -> None:
    assert ask(conn, OWN).effects[0].origin_text == "Your assumption"


def test_every_sentence_has_if_and_may(conn: Any) -> None:
    found = ask(conn, OWN, BCG, {**OWN, "change": "less_demand"})
    for effect in found.effects:
        assert effect.sentence.startswith("If ") and " may " in effect.sentence
    assert found.could_change


def test_price_gives_direction_only(conn: Any) -> None:
    found = ask(conn, BCG, target="price")
    assert "prices may rise" in found.effects[0].sentence
    assert "EUR/MWh" not in found.model_dump_json()


def test_old_outlook_has_a_warning(conn: Any) -> None:
    effect = ask(conn, BCG).effects[0]
    assert any("older forecast" in w for w in effect.warnings)
    assert "BCG" in effect.origin_text and "2025-05-31" in effect.origin_text
    assert effect.at_most.value == 12.5


def test_no_sum_of_effects(conn: Any) -> None:
    assert set(scenarios.Scenario.model_fields) == {"target", "period", "effects", "could_change"}
    with pytest.raises(ValueError, match="one to six"):
        ask(conn, *[OWN] * 7)


def test_the_past_is_refused(conn: Any) -> None:
    with pytest.raises(ValueError, match="future"):
        ask(conn, OWN, period=(date(2025, 1, 1), date(2025, 12, 31)))


def test_a_trend_uses_a_stored_difference(conn: Any) -> None:
    number = analysis.StoredNumber(
        key="net:difference", label="x", value=2.0, unit="TWh", start="2025-01-01",
        end="2026-01-01", ref="res:abcd1234:net:difference",
    )  # fmt: skip
    analysis.keep(conn, "abcd1234", "compare_periods", {}, [], [], [number])
    trend = {"name": "imports grow as before", "change": "more_demand", "origin": "trend",
             "ref": number.ref}  # fmt: skip
    effect = ask(conn, trend).effects[0]
    assert (effect.at_most.value, effect.at_most.unit) == (2.0, "TWh")


def test_planned_outage_outside_the_period_is_said(conn: Any) -> None:
    cancel = {"name": "x", "change": "more_generation", "origin": "planned",
              "message_ids": stop_ids()}  # fmt: skip
    with pytest.raises(ValueError, match="no lost energy"):
        ask(conn, cancel, period=(date(2031, 1, 1), date(2031, 12, 31)))
