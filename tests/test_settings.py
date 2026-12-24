"""Per-user settings and their allowed ranges."""

from datetime import datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from signal380 import settings
from signal380.rules import Event, config
from signal380.settings import UserSettings, apply_filter, load_user

START = datetime.fromisoformat("2026-11-30T08:00:00Z")


def event(
    deviation: float,
    mad: float | None = 10.0,
    periods: int = 1,
    rule: str = "price_spike",
    series: str = "imbalance_price",
    resolution_min: int = 15,
) -> Event:
    end = START + timedelta(minutes=resolution_min * (periods - 1))
    return Event(rule=rule, series=series, start_ts=f"{START:%Y-%m-%dT%H:%M:%SZ}",
                 end_ts=f"{end:%Y-%m-%dT%H:%M:%SZ}", peak_value=deviation, reference_value=0,
                 deviation=deviation, deviation_mad=mad)  # fmt: skip


STORED = [event(100, mad=4), event(200, mad=5, periods=2), event(-400, mad=-9, periods=3)]


def test_s1_two_profiles_filter_the_same_events_differently_and_state_settings() -> None:
    engineer, analyst = load_user("grid_engineer"), load_user("market_analyst")
    seen_engineer = apply_filter(STORED, engineer)
    seen_analyst = apply_filter(STORED, analyst)
    assert [e.deviation for e in seen_engineer] == [200, -400]
    assert [e.deviation for e in seen_analyst] == [-400]
    assert engineer.used()["price_spike.floor"] == 150
    assert analyst.used()["price_spike.floor"] == 300


def test_s2_a_multiple_outside_the_range_is_refused_with_the_range() -> None:
    with pytest.raises(ValidationError, match=r"price_spike\.multiple.*from 1\.5 to 6"):
        UserSettings.model_validate({"price_spike.multiple": 20})


def test_s3_no_settings_gives_the_stated_defaults() -> None:
    assert UserSettings().used() == {
        "price_spike.floor": 300,
        "price_spike.multiple": 3,
        "price_spike.min_periods": 1,
        "negative_price.min_periods": 1,
        "series_watched": "all",
        "channel": "email",
        "digest_time": "07:00",
        "explanations": "on",
    }


def test_s4_without_settings_all_stored_events_appear() -> None:
    hidden = [*STORED, event(1, mad=0.1)]
    assert apply_filter(hidden, None) == hidden


def test_min_periods_counts_the_event_length_at_its_resolution() -> None:
    hourly = [event(500, periods=2, resolution_min=60)]
    two = UserSettings.model_validate({"price_spike.min_periods": 3})
    assert apply_filter(hourly, two, resolution_min=60) == []
    assert apply_filter(hourly, two, resolution_min=15) == hourly  # 5 quarter-hours


def test_negative_price_uses_its_own_min_periods_and_no_floor() -> None:
    short, long = (
        event(-1, mad=None, rule="negative_price"),
        event(-1, mad=None, periods=2, rule="negative_price"),
    )
    two = UserSettings.model_validate({"negative_price.min_periods": 2})
    assert apply_filter([short, long], two) == [long]


def test_system_rules_are_not_filtered_by_thresholds() -> None:
    gap = event(3, mad=None, rule="data_gap")
    strict = UserSettings.model_validate({"price_spike.floor": 9000})
    assert apply_filter([gap], strict) == [gap]


def test_series_watched_hides_other_series() -> None:
    watched = UserSettings.model_validate({"series_watched": ["system_imbalance"]})
    assert apply_filter(STORED, watched) == []


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("price_spike.floor", "150"),
        ("price_spike.floor", -150),
        ("price_spike.floor", 10**12),
        ("price_spike.floor", float("nan")),
        ("price_spike.multiple", True),
        ("price_spike.min_periods", 1.5),
        ("price_spike.min_periods", 9),
        ("negative_price.min_periods", 0),
        ("series_watched", ["no_such_series"]),
        ("series_watched", "imbalance_price"),
        ("channel", "teams"),
        ("digest_time", "25:00"),
        ("digest_time", 450),
        ("explanations", True),
    ],
)
def test_a_bad_value_is_refused_naming_the_setting_and_what_is_allowed(
    setting: str, value: object
) -> None:
    with pytest.raises(ValidationError, match=f"{setting.replace('.', chr(92) + '.')} must be"):
        UserSettings.model_validate({setting: value})


def test_an_unknown_setting_is_refused() -> None:
    with pytest.raises(ValidationError):
        UserSettings.model_validate({"unusual_value.z": 1})


@pytest.mark.parametrize("name", ["../rules", "nobody"])
def test_an_unknown_profile_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="no such user"):
        load_user(name)


def test_every_user_setting_in_rules_yaml_has_a_field() -> None:
    assert set(UserSettings().used()) == set(config()["user_settings"])
    assert set(settings.SPECS) == set(config()["user_settings"])


ANY_VALUE = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(), st.text(max_size=8))


@given(st.sampled_from(sorted(config()["user_settings"])), ANY_VALUE)
def test_any_value_is_either_refused_or_within_the_allowed_range(key: str, value: object) -> None:
    spec = config()["user_settings"][key]
    try:
        accepted = UserSettings.model_validate({key: value}).used()[key]
    except ValidationError:
        return
    if "min" in spec:
        assert spec["min"] <= accepted <= spec["max"]


@given(st.lists(st.floats(-1e6, 1e6), max_size=20), st.floats(20, 10000))
def test_a_higher_floor_never_shows_more(deviations: list[float], floor: float) -> None:
    events = [event(d) for d in deviations]
    low = apply_filter(events, UserSettings.model_validate({"price_spike.floor": 20}))
    high = apply_filter(events, UserSettings.model_validate({"price_spike.floor": floor}))
    assert all(e in low for e in high)
