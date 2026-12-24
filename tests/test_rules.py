"""The five rules, each on small hand-made series with exact numbers."""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from signal380 import db, rules
from signal380.rules import RULES_FILE, Point, detect


def series(values: list[float], sim: int = 0) -> list[Point]:
    """Quarter-hours from 2026-11-29T00:00Z; the first `sim` points are simulated."""
    t0 = datetime(2026, 11, 29, tzinfo=UTC)
    return [
        Point(ts=(t0 + i * timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ"), value=v,
              is_simulated=i < sim)
        for i, v in enumerate(values)
    ]  # fmt: skip


def weekly(values: list[float], start: str = "2026-08-31T10:00:00Z", sim: int = 0) -> list[Point]:
    t0 = datetime.fromisoformat(start)
    return [
        Point(ts=(t0 + timedelta(weeks=i)).strftime("%Y-%m-%dT%H:%M:%SZ"), value=v,
              is_simulated=i < sim)
        for i, v in enumerate(values)
    ]  # fmt: skip


# ---- price_spike -------------------------------------------------------------------------


def test_spike_in_a_flat_series_is_flagged_with_reference_and_deviation() -> None:
    values = [50.0] * 20 + [300.0] + [50.0] * 3
    (event,) = detect("price_spike", series(values)).events
    assert event.rule == "price_spike"
    assert event.start_ts == event.end_ts == series(values)[20].ts
    assert (event.peak_value, event.reference_value, event.deviation) == (300.0, 50.0, 250.0)
    assert event.baseline_n == 20


def test_negative_direction_spike_is_flagged() -> None:
    values = [50.0] * 20 + [-300.0] + [50.0] * 3
    (event,) = detect("price_spike", series(values)).events
    assert event.peak_value == -300.0 and event.deviation == -350.0


def test_adjacent_flags_merge_into_one_event_with_the_largest_deviation_as_peak() -> None:
    values = [50.0] * 20 + [300.0, 320.0] + [50.0] * 3
    (event,) = detect("price_spike", series(values)).events
    assert event.start_ts == series(values)[20].ts and event.end_ts == series(values)[21].ts
    assert (event.peak_value, event.deviation) == (320.0, 270.0)


def test_detection_uses_the_lowest_allowed_floor_of_20() -> None:
    """Detection runs at the most sensitive allowed settings; users filter later (T6)."""
    result = detect("price_spike", series([50.0] * 20 + [69.0]))
    assert result.events == [] and result.skipped is None  # 19 is under the floor of 20
    (event,) = detect("price_spike", series([50.0] * 20 + [75.0])).events
    assert event.deviation == 25.0


def test_detection_uses_the_lowest_allowed_multiple_of_1_5() -> None:
    """A full 24 h window of -20/+20: median 0, MAD 20; threshold max(20, 1.5 x 20) = 30."""
    base = [-20.0, 20.0] * 50
    last = series([*base, 0.0])[-1].ts
    assert [
        e for e in detect("price_spike", series([*base, 29.0])).events if e.end_ts == last
    ] == []
    (event,) = [e for e in detect("price_spike", series([*base, 35.0])).events if e.end_ts == last]
    assert (event.start_ts, event.reference_value, event.deviation) == (last, 0.0, 35.0)
    assert event.deviation_mad == 1.75


def test_noisy_series_without_a_jump_is_not_flagged() -> None:
    values = [50.0, 52.0, 48.0, 51.0, 49.0, 53.0, 47.0, 50.0] * 3
    assert detect("price_spike", series(values)).events == []


def test_simulated_rows_never_enter_the_baseline() -> None:
    """20 simulated rows at 500 would drag the median; only the 12 real rows count."""
    values = [500.0] * 20 + [50.0] * 12 + [300.0]
    (event,) = detect("price_spike", series(values, sim=20)).events
    assert (event.reference_value, event.baseline_n) == (50.0, 12)


def test_a_simulated_row_is_not_itself_flagged() -> None:
    values = [50.0] * 20 + [300.0] + [50.0] * 3
    sim = series(values)
    sim[20] = sim[20].model_copy(update={"is_simulated": True})
    assert detect("price_spike", sim).events == []


def test_with_fewer_than_8_earlier_real_periods_the_rule_is_skipped_with_a_reason() -> None:
    result = detect("price_spike", series([50.0] * 7 + [400.0]))
    assert result.events == [] and result.skipped is not None and "8" in result.skipped
    assert len(detect("price_spike", series([50.0] * 8 + [400.0])).events) == 1


# ---- negative_price ----------------------------------------------------------------------


def test_one_negative_period_is_one_event() -> None:
    (event,) = detect("negative_price", series([10.0, 10.0, -5.0, 10.0, 10.0, 10.0])).events
    assert event.start_ts == event.end_ts == series([0.0] * 3)[2].ts
    assert (event.peak_value, event.reference_value, event.deviation) == (-5.0, 0.0, -5.0)


def test_one_period_at_or_above_zero_does_not_close_the_event() -> None:
    (event,) = detect("negative_price", series([-5.0, 3.0, -8.0, 10.0, 10.0, 10.0])).events
    assert event.end_ts == series([0.0] * 3)[2].ts and event.peak_value == -8.0


def test_two_periods_at_or_above_zero_close_the_event() -> None:
    values = [-5.0, 0.0, 4.0, -8.0, 10.0]
    assert [e.peak_value for e in detect("negative_price", series(values)).events] == [-5.0, -8.0]


def test_zero_is_not_negative_and_simulated_rows_are_ignored() -> None:
    assert detect("negative_price", series([0.0, 0.0, 1.0])).events == []
    assert detect("negative_price", series([-5.0, 10.0], sim=1)).events == []


# ---- unusual_value -----------------------------------------------------------------------

WEEKS = [100.0, 102.0, 98.0, 101.0, 99.0, 100.0]  # mean 100, sample sd sqrt(2)


def test_a_value_far_from_the_same_hour_of_earlier_weeks_is_flagged() -> None:
    (event,) = detect("unusual_value", weekly([*WEEKS, 150.0])).events
    assert (event.reference_value, event.deviation, event.baseline_n) == (100.0, 50.0, 6)
    assert event.start_ts == "2026-10-12T10:00:00Z"


def test_a_value_within_3_standard_deviations_is_not_flagged() -> None:
    """z = 3 / sqrt(2) = 2.12."""
    result = detect("unusual_value", weekly([*WEEKS, 103.0]))
    assert result.events == [] and result.skipped is None


def test_only_the_last_8_weeks_form_the_baseline() -> None:
    values = [1000.0, 1000.0, 100.0, 102.0, 98.0, 101.0, 99.0, 100.0, 100.0, 100.0, 160.0]
    (event,) = detect("unusual_value", weekly(values, start="2026-10-26T11:00:00Z")).events
    assert (event.reference_value, event.baseline_n) == (100.0, 8)


def test_simulated_weeks_are_not_used_and_the_answer_can_state_the_weeks_left() -> None:
    values = [500.0] * 4 + [100.0, 102.0, 98.0, 150.0]
    (event,) = detect("unusual_value", weekly(values, sim=4)).events
    assert (event.reference_value, event.baseline_n) == (100.0, 3)


def test_fewer_than_2_weeks_of_real_history_is_skipped_with_the_reason() -> None:
    result = detect("unusual_value", weekly([100.0, 150.0]))
    assert result.events == [] and result.skipped is not None and "2" in result.skipped


def test_a_flat_history_is_skipped_never_divided_by_zero() -> None:
    result = detect("unusual_value", weekly([100.0] * 6 + [150.0]))
    assert result.events == [] and result.skipped is not None and "flat" in result.skipped


def test_the_same_hour_of_the_week_is_matched_in_brussels_time_across_a_clock_change() -> None:
    """12:00 local every Monday: 10:00Z until 19 Oct, 11:00Z from 26 Oct (clock change 25 Oct)."""
    points = [
        Point(ts=ts, value=v)
        for ts, v in [
            ("2026-09-21T10:00:00Z", 100.0), ("2026-09-28T10:00:00Z", 102.0),
            ("2026-10-05T10:00:00Z", 98.0), ("2026-10-12T10:00:00Z", 101.0),
            ("2026-10-19T10:00:00Z", 99.0), ("2026-10-26T11:00:00Z", 150.0),
        ]
    ]  # fmt: skip
    (event,) = detect("unusual_value", points).events
    assert event.baseline_n == 5 and event.reference_value == 100.0


def test_every_quarter_hour_of_the_same_hour_of_earlier_weeks_is_in_the_baseline() -> None:
    """Weeks 1 and 2 have 10:00 and 10:30 only; 10:15 of week 3 is judged against all four."""
    points = [
        Point(ts=ts, value=v)
        for ts, v in [
            ("2026-11-02T10:00:00Z", 99.0), ("2026-11-02T10:30:00Z", 101.0),
            ("2026-11-09T10:00:00Z", 100.0), ("2026-11-09T10:30:00Z", 100.0),
            ("2026-11-16T10:15:00Z", 150.0),
        ]
    ]  # fmt: skip
    (event,) = detect("unusual_value", points).events
    assert (event.start_ts, event.reference_value, event.baseline_n) == (points[-1].ts, 100.0, 2)


def test_earlier_quarter_hours_of_the_same_week_are_not_a_baseline_week() -> None:
    points = [
        Point(ts=ts, value=v)
        for ts, v in [
            ("2026-11-02T10:00:00Z", 100.0), ("2026-11-02T10:30:00Z", 102.0),
            ("2026-11-09T10:00:00Z", 99.0), ("2026-11-09T10:15:00Z", 150.0),
        ]
    ]  # fmt: skip
    result = detect("unusual_value", points)
    assert result.events == [] and result.skipped is not None


def test_one_week_with_one_value_is_skipped_even_if_one_week_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = rules.config()
    cfg["system"]["baseline_min_weeks"] = 1
    monkeypatch.setattr(rules, "config", lambda: cfg)
    result = detect("unusual_value", weekly([100.0, 150.0]))
    assert result.events == [] and result.skipped is not None


# ---- data_gap ----------------------------------------------------------------------------


def test_more_than_2_missing_periods_in_a_row_is_a_gap() -> None:
    times = ["00:00", "00:15", "01:15", "01:30"]
    pts = [Point(ts=f"2026-11-29T{t}:00Z", value=1.0) for t in times]
    (event,) = detect("data_gap", pts).events
    assert (event.start_ts, event.end_ts) == ("2026-11-29T00:30:00Z", "2026-11-29T01:00:00Z")
    assert (event.peak_value, event.reference_value, event.deviation) == (3.0, 0.0, 3.0)


def test_exactly_2_missing_periods_is_not_a_gap() -> None:
    pts = [Point(ts=t, value=1.0) for t in ("2026-11-29T00:15:00Z", "2026-11-29T01:00:00Z")]
    assert detect("data_gap", pts).events == []


def test_the_day_the_clocks_change_has_no_false_gap() -> None:
    """100 quarter-hours of 25 Oct 2026 in UTC, as the collector stores them."""
    t0 = datetime(2026, 10, 24, 22, 0, tzinfo=UTC)
    pts = [Point(ts=(t0 + timedelta(minutes=15 * i)).strftime("%Y-%m-%dT%H:%M:%SZ"), value=1.0)
           for i in range(100)]  # fmt: skip
    assert detect("data_gap", pts).events == []


def hourly(values: list[float], skip: int = 0) -> list[Point]:
    """Hours from 2026-11-29T00:00Z; `skip` hours are left out after the first point."""
    t0 = datetime(2026, 11, 29, tzinfo=UTC)
    hours = [0, *range(1 + skip, len(values) + skip)]
    return [Point(ts=(t0 + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ"), value=v)
            for h, v in zip(hours, values, strict=True)]  # fmt: skip


def test_an_hourly_series_has_no_false_gap_and_a_real_one_is_counted_in_hours() -> None:
    assert detect("data_gap", hourly([1.0] * 24), resolution_min=60).events == []
    (event,) = detect("data_gap", hourly([1.0] * 5, skip=3), resolution_min=60).events
    assert (event.start_ts, event.end_ts, event.peak_value) == (
        "2026-11-29T01:00:00Z", "2026-11-29T03:00:00Z", 3.0
    )  # fmt: skip


def test_the_spike_window_of_an_hourly_series_is_24_points() -> None:
    """30 old hours at 500 fall outside the 24 h window; the reference is the last 24 at 50."""
    points = hourly([500.0] * 30 + [50.0] * 24 + [300.0])
    (event,) = [e for e in detect("price_spike", points, resolution_min=60).events
                if e.end_ts == points[-1].ts]  # fmt: skip
    assert (event.reference_value, event.baseline_n) == (50.0, 24)


# ---- stale_source ------------------------------------------------------------------------

FETCHES = [Point(ts="2026-11-30T07:45:00Z", value=0.0), Point(ts="2026-11-30T08:00:00Z", value=0.0)]


def test_a_source_not_updated_within_2_refresh_intervals_is_stale() -> None:
    """Refresh every 15 minutes: the limit is 30 minutes, and exactly 30 is still fresh."""
    assert detect("stale_source", FETCHES, now="2026-11-30T08:30:00Z", refresh_min=15).events == []
    (event,) = detect("stale_source", FETCHES, now="2026-11-30T08:31:00Z", refresh_min=15).events
    assert (event.start_ts, event.end_ts) == ("2026-11-30T08:00:00Z", "2026-11-30T08:31:00Z")
    assert (event.peak_value, event.reference_value, event.deviation) == (31.0, 30.0, 1.0)


def test_stale_source_without_a_refresh_interval_is_skipped_with_a_reason() -> None:
    result = detect("stale_source", FETCHES, now="2026-11-30T09:00:00Z")
    assert result.events == [] and result.skipped is not None and "refresh" in result.skipped


# ---- event record ------------------------------------------------------------------------


def test_an_event_carries_its_series_rules_version_fetch_and_deviation_in_mad() -> None:
    """History -20/+20 has MAD 20; a value of 70 deviates 70 = 3.5 MAD."""
    points = [p.model_copy(update={"fetch_id": f"f{i}"}) for i, p in
              enumerate(series([-20.0, 20.0] * 10 + [70.0]))]  # fmt: skip
    events = detect("price_spike", points, series_id="imbalance_price").events
    (event,) = [e for e in events if e.end_ts == points[-1].ts]
    version = str(yaml.safe_load(RULES_FILE.read_text(encoding="utf-8"))["version"])
    assert (event.series, event.rules_version, event.fetch_id) == (
        "imbalance_price",
        version,
        "f20",
    )
    assert event.deviation_mad == 3.5
    assert event.id.startswith("ev-")


def test_deviation_in_mad_is_empty_when_mad_is_zero() -> None:
    (event,) = detect("price_spike", series([50.0] * 20 + [300.0])).events
    assert event.deviation_mad is None


def test_events_are_stored_in_market_event_and_a_rerun_adds_nothing(
    conn: sqlite3.Connection,
) -> None:
    found = detect("negative_price", series([10.0, -5.0, 10.0, 10.0]), series_id="imbalance_price")
    rows = [e.model_dump() for e in found.events]
    assert db.upsert(conn, "market_event", rows, ("id",)) == 1
    assert db.upsert(conn, "market_event", rows, ("id",)) == 0
    got = conn.execute("SELECT series, rule, peak_value FROM market_event").fetchone()
    assert tuple(got) == ("imbalance_price", "negative_price", -5.0)


# ---- all rules ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rule", ["price_spike", "negative_price", "unusual_value", "data_gap", "stale_source"]
)
def test_an_empty_series_is_skipped_with_a_reason_for_every_rule(rule: str) -> None:
    result = detect(rule, [], now="2026-11-30T09:00:00Z", refresh_min=15)
    assert result.events == [] and result.skipped == "no data"


def test_unknown_rule_is_refused() -> None:
    with pytest.raises(ValueError, match="rule"):
        detect("nope", series([1.0]))
