"""Personal data is removed from stored text; dates and document numbers are not."""

from signal380.scrub import scrub


def test_addresses_and_phone_numbers_are_removed() -> None:
    text = scrub("Mail jan@example.com or call +32 2 123 45 67.")
    assert "jan@example.com" not in text and "123 45 67" not in text
    assert text.count("[removed]") == 2


def test_dates_and_numbers_stay() -> None:
    text = "2026-12-02, 02-12-2026, CELEX:32026R2534, 15 000 MW"
    assert scrub(text) == text
