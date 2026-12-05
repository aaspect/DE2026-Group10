import re
from datetime import UTC, datetime

import pytest

from elering_prices.config import BiddingZone
from elering_prices.periods import (
    PeriodError,
    expected_interval_count,
    resolve_backfill_period,
    resolve_daily_period,
    resolve_period,
    split_chunks,
)

ZONE_EE = BiddingZone(
    code="EE",
    name="Estonia",
    historical_mtu_minutes=60,
    current_mtu_minutes=15,
    valid_from=datetime(1970, 1, 1, 0, 0, tzinfo=UTC),
    mtu_switch_utc=datetime(2025, 9, 30, 22, 0, tzinfo=UTC),
)


@pytest.mark.parametrize(
    ("now", "expected_start", "expected_end", "expected_label", "expected_slots"),
    [
        pytest.param(
            datetime(2026, 11, 22, 12, 30, tzinfo=UTC),
            datetime(2026, 11, 22, 22, 0, tzinfo=UTC),
            datetime(2026, 11, 23, 22, 0, tzinfo=UTC),
            "2026-11-23 (Europe/Tallinn)",
            96,
            id="standard-winter-day-24h",
        ),
        pytest.param(
            datetime(2026, 3, 28, 12, 30, tzinfo=UTC),
            datetime(2026, 3, 28, 22, 0, tzinfo=UTC),
            datetime(2026, 3, 29, 21, 0, tzinfo=UTC),
            "2026-03-29 (Europe/Tallinn)",
            92,
            id="spring-dst-day-23h",
        ),
        pytest.param(
            datetime(2026, 10, 24, 11, 30, tzinfo=UTC),
            datetime(2026, 10, 24, 21, 0, tzinfo=UTC),
            datetime(2026, 10, 25, 22, 0, tzinfo=UTC),
            "2026-10-25 (Europe/Tallinn)",
            100,
            id="autumn-dst-day-25h",
        ),
        pytest.param(
            # 22:30 UTC on Nov 22 is already 00:30 on Nov 23 in Tallinn (UTC+2), so D+1 is Nov 24.
            datetime(2026, 11, 22, 22, 30, tzinfo=UTC),
            datetime(2026, 11, 23, 22, 0, tzinfo=UTC),
            datetime(2026, 11, 24, 22, 0, tzinfo=UTC),
            "2026-11-24 (Europe/Tallinn)",
            96,
            id="late-utc-evening-rolls-tallinn-date",
        ),
    ],
)
def test_resolve_daily_period_handles_standard_and_dst_days(
    now: datetime,
    expected_start: datetime,
    expected_end: datetime,
    expected_label: str,
    expected_slots: int,
) -> None:
    period = resolve_daily_period(now)

    assert period.start_utc == expected_start
    assert period.end_utc == expected_end
    assert period.label() == expected_label
    assert expected_interval_count(period.start_utc, period.end_utc, ZONE_EE) == expected_slots


@pytest.mark.parametrize(
    ("start_utc", "end_utc", "expected_slots"),
    [
        pytest.param(
            datetime(2025, 9, 29, 0, 0, tzinfo=UTC),
            datetime(2025, 9, 30, 0, 0, tzinfo=UTC),
            24,
            id="pre-switch-hourly-day",
        ),
        pytest.param(
            datetime(2025, 10, 1, 0, 0, tzinfo=UTC),
            datetime(2025, 10, 2, 0, 0, tzinfo=UTC),
            96,
            id="post-switch-15min-day",
        ),
        pytest.param(
            datetime(2025, 9, 30, 0, 0, tzinfo=UTC),
            datetime(2025, 10, 1, 0, 0, tzinfo=UTC),
            30,
            id="mtu-switch-utc-day-22-hourly-plus-8-quarter",
        ),
    ],
)
def test_expected_interval_count_across_mtu_regimes(
    start_utc: datetime, end_utc: datetime, expected_slots: int
) -> None:
    assert expected_interval_count(start_utc, end_utc, ZONE_EE) == expected_slots


def test_expected_interval_count_across_four_day_mtu_switch_window() -> None:
    start_utc = datetime(2025, 9, 29, 0, 0, tzinfo=UTC)
    end_utc = datetime(2025, 10, 3, 0, 0, tzinfo=UTC)

    # 46 pre-switch hourly intervals + 200 post-switch 15-min intervals = 246 per zone.
    assert expected_interval_count(start_utc, end_utc, ZONE_EE) == 246


def test_resolve_backfill_period_returns_inclusive_utc_range() -> None:
    now = datetime(2026, 11, 22, 12, 30, tzinfo=UTC)
    period = resolve_backfill_period(now, "2025-09-29", "2025-10-02")

    assert period.start_utc == datetime(2025, 9, 29, 0, 0, tzinfo=UTC)
    assert period.end_utc == datetime(2025, 10, 3, 0, 0, tzinfo=UTC)
    assert period.label() == "2025-09-29..2025-10-02 (UTC)"


def test_resolve_backfill_period_allows_end_date_equal_to_local_tomorrow() -> None:
    now = datetime(2026, 11, 22, 12, 30, tzinfo=UTC)
    period = resolve_backfill_period(now, "2026-11-22", "2026-11-23")

    assert period.start_utc == datetime(2026, 11, 22, 0, 0, tzinfo=UTC)
    assert period.end_utc == datetime(2026, 11, 24, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("mode", "start", "end", "expected_message"),
    [
        pytest.param(
            "daily",
            "2025-09-29",
            "2025-10-02",
            "--start-date and --end-date are only allowed in backfill mode",
            id="dates-in-daily-mode",
        ),
        pytest.param(
            "backfill",
            None,
            None,
            "--start-date and --end-date must be given together",
            id="missing-both-dates",
        ),
        pytest.param(
            "backfill",
            "2025-09-29",
            None,
            "--start-date and --end-date must be given together",
            id="missing-end-date",
        ),
        pytest.param(
            "backfill",
            "2025-13-01",
            "2025-10-02",
            "--start-date '2025-13-01' is not a valid date (expected YYYY-MM-DD)",
            id="malformed-start-date",
        ),
        pytest.param(
            "backfill",
            "2025-10-05",
            "2025-10-01",
            "start date 2025-10-05 is after end date 2025-10-01",
            id="start-after-end",
        ),
        pytest.param(
            "backfill",
            "2026-11-22",
            "2026-11-24",
            "end date 2026-11-24 is after tomorrow (2026-11-23 Europe/Tallinn)",
            id="end-after-local-tomorrow",
        ),
    ],
)
def test_resolve_period_refuses_invalid_bounds(
    mode: str, start: str | None, end: str | None, expected_message: str
) -> None:
    now = datetime(2026, 11, 22, 12, 30, tzinfo=UTC)

    with pytest.raises(PeriodError, match=re.escape(expected_message)):
        resolve_period(mode, now, start, end)


def test_split_chunks_divides_one_year_span_contiguously() -> None:
    now = datetime(2026, 11, 22, 12, 30, tzinfo=UTC)
    period = resolve_backfill_period(now, "2025-01-01", "2025-12-31")

    chunks = split_chunks(period, chunk_days=31)

    assert len(chunks) == 12
    assert chunks[0][0] == period.start_utc
    assert chunks[-1][1] == period.end_utc
    for previous, following in zip(chunks, chunks[1:], strict=False):
        assert previous[1] == following[0]
