"""The brief holds only statements whose stored number backs them."""

from datetime import date

import pytest
from conftest import Get
from test_dataset import DECEMBER, FLOW, Y2026
from test_scenarios import OWN, ask

from signal380 import analysis, brief, wording

TODAY = date(2026, 12, 25)


def france(get: Get) -> str:
    chosen = get("ods026", FLOW, Y2026, controlarea="France")
    result = analysis.analyse(get.conn, "total", [chosen.data_id], {})
    return next(n.ref for n in result.numbers if n.key == "import")


def line(text: str, ref: str, label: str = "fact", section: str = "What changed") -> brief.Line:
    return brief.Line.model_validate({"text": text, "ref": ref, "label": label, "section": section})


def made(get: Get, *lines: brief.Line, not_found: tuple[str, ...] = ()) -> brief.Brief:
    return brief.make_brief(get.conn, "France", list(lines), list(not_found), TODAY)


def test_a_right_number_is_kept(get: Get) -> None:
    found = made(get, line("Belgium imported 14.6 TWh from France in 2026", france(get)))
    assert (found.kept, found.dropped) == (1, [])
    assert "Belgium imported 14.6 TWh" in found.text


def test_a_wrong_number_is_dropped(get: Get) -> None:
    found = made(get, line("Belgium imported 58.6 TWh from France", france(get)))
    assert found.kept == 0 and "58.6" in found.dropped[0].why


def test_a_wrong_unit_is_dropped(get: Get) -> None:
    found = made(get, line("Belgium imported 14.6 GWh from France", france(get)))
    assert found.kept == 0 and "unit" in found.dropped[0].why


def test_unknown_ref_is_dropped(get: Get) -> None:
    found = made(get, line("Imports were high", "res:00000000:import"))
    assert "unknown ref" in found.dropped[0].why


def test_code_writes_value_unit_period_and_link(get: Get) -> None:
    text = made(get, line("Imports from France were large", france(get))).text
    for part in ("14.64 TWh", "2026-01-01 to 2026-12-23", "Import (to Belgium)",
                 "https://opendata.elia.be", "CC BY 4.0"):  # fmt: skip
        assert part in text


def test_influence_needs_the_three_checks(get: Get) -> None:
    found = made(get, line("Imports rose with the maintenance", france(get), "influence"))
    assert "three checks" in found.dropped[0].why


@pytest.mark.parametrize("words", ["because of", "caused by", "due to", "which led to"])
def test_cause_words_are_dropped(get: Get, words: str) -> None:
    found = made(get, line(f"Imports were high {words} the maintenance", france(get)))
    assert "cause" in found.dropped[0].why


@pytest.mark.parametrize(
    "text",
    [
        "Imports stay high in 2027",
        "Imports will stay high",
        "Stable until 2026-12-31",
        "Stable until 31 December 2026",
    ],
)
def test_future_date_needs_a_scenario(get: Get, text: str) -> None:
    found = made(get, line(text, france(get)))
    assert "scenario" in found.dropped[0].why


def test_scenario_text_is_the_stored_sentence(get: Get) -> None:
    effect = ask(get.conn, OWN).effects[0]
    found = made(get, line("Imports will surely collapse", effect.at_most.ref, "scenario"))
    assert effect.sentence in found.text and "collapse" not in found.text
    assert "## Possible, not certain" in found.text and "Your assumption" in found.text
    wrong = made(get, line("Imports were 1.0 TWh", effect.at_most.ref))
    assert wrong.kept == 0
    other = made(get, line("x", france(get), "scenario"))
    assert other.kept == 0


def test_nothing_left_says_no_suitable_data(get: Get) -> None:
    found = made(get, line("58.6 TWh", france(get)), not_found=("A gas price for today",))
    assert "No suitable data" in found.text and "A gas price for today" in found.text


def test_numbers_cannot_enter_through_title_or_not_found(get: Get) -> None:
    found = brief.make_brief(
        get.conn, "Imports of 99 TWh", [], ["Exports of 5 TWh were not found"], TODAY
    )
    assert "99" not in found.text and "5 TWh" not in found.text and len(found.dropped) == 2


def test_sections_keep_their_order(get: Get) -> None:
    ref = france(get)
    text = made(
        get,
        line("Later", ref, section="What comes next"),
        line("First", ref, section="What changed"),
        line("Middle", ref, "interpretation", "Why it matters"),
    ).text
    assert text.index("First") < text.index("Middle") < text.index("Later")
    assert "Interpretation: Middle" in text


def test_doubtful_values_are_said(get: Get) -> None:
    chosen = get("ods134", "imbalanceprice", DECEMBER)
    result = analysis.analyse(get.conn, "summary", [chosen.data_id], {})
    ref = next(n.ref for n in result.numbers if n.key == "highest")
    found = made(get, line("The price reached 14,400 €/MWh on 7 December", ref))
    assert found.kept == 1 and "marked doubtful" in found.text


def test_financial_results_are_not_a_cause(get: Get) -> None:
    found = made(get, not_found=("Financial results of the link",))
    assert found.dropped == []
    assert wording.CAUSE.search("as a result of the work") and wording.CAUSE.search(
        "it resulted in"
    )
