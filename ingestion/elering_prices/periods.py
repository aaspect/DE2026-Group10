"""UTC half-open windows, chunk splitting, and expected interval counts for Elering price runs."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from elering_prices.config import BiddingZone, ConfigError

TALLINN_TZ = ZoneInfo("Europe/Tallinn")


class PeriodError(ConfigError):
    """The mode and dates given on the command line do not describe a valid period."""


@dataclass(frozen=True)
class Period:
    start_utc: datetime  # inclusive
    end_utc: datetime  # exclusive
    label_text: str

    def __post_init__(self) -> None:
        if self.start_utc >= self.end_utc:
            raise PeriodError(
                f"period start {self.start_utc.isoformat()} must be before end "
                f"{self.end_utc.isoformat()}"
            )

    def label(self) -> str:
        return self.label_text


def resolve_period(mode: str, now: datetime, start: str | None, end: str | None) -> Period:
    """Resolve the capture window for `daily` or `backfill` mode."""
    dates_given = start is not None or end is not None
    if mode == "daily":
        if dates_given:
            raise PeriodError("--start-date and --end-date are only allowed in backfill mode")
        return resolve_daily_period(now)
    if mode == "backfill":
        return resolve_backfill_period(now, start, end)
    raise PeriodError(f"unknown mode '{mode}'")


def resolve_daily_period(now: datetime) -> Period:
    """Resolve the next Europe/Tallinn calendar day (D+1) as a half-open UTC window."""
    local_today = now.astimezone(TALLINN_TZ).date()
    target_date = local_today + timedelta(days=1)
    next_day = target_date + timedelta(days=1)
    start_utc = datetime(
        target_date.year, target_date.month, target_date.day, tzinfo=TALLINN_TZ
    ).astimezone(UTC)
    end_utc = datetime(next_day.year, next_day.month, next_day.day, tzinfo=TALLINN_TZ).astimezone(
        UTC
    )
    return Period(
        start_utc=start_utc,
        end_utc=end_utc,
        label_text=f"{target_date.isoformat()} (Europe/Tallinn)",
    )


def resolve_backfill_period(now: datetime, start: str | None, end: str | None) -> Period:
    """Resolve an inclusive UTC date range for backfill mode."""
    if start is None or end is None:
        raise PeriodError("--start-date and --end-date must be given together")
    start_date = _parse_date(start, "--start-date")
    end_date = _parse_date(end, "--end-date")
    if start_date > end_date:
        raise PeriodError(f"start date {start_date} is after end date {end_date}")
    local_tomorrow = now.astimezone(TALLINN_TZ).date() + timedelta(days=1)
    if end_date > local_tomorrow:
        raise PeriodError(
            f"end date {end_date} is after tomorrow ({local_tomorrow} Europe/Tallinn)"
        )
    start_utc = datetime(start_date.year, start_date.month, start_date.day, tzinfo=UTC)
    end_utc = datetime(end_date.year, end_date.month, end_date.day, tzinfo=UTC) + timedelta(days=1)
    return Period(
        start_utc=start_utc,
        end_utc=end_utc,
        label_text=f"{start_date.isoformat()}..{end_date.isoformat()} (UTC)",
    )


def split_chunks(period: Period, chunk_days: int) -> list[tuple[datetime, datetime]]:
    """Split `period` into contiguous half-open UTC windows of at most `chunk_days` days."""
    chunks: list[tuple[datetime, datetime]] = []
    step = timedelta(days=chunk_days)
    cursor = period.start_utc
    while cursor < period.end_utc:
        chunk_end = min(cursor + step, period.end_utc)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end
    return chunks


def expected_interval_count(start_utc: datetime, end_utc: datetime, zone: BiddingZone) -> int:
    """Return the exact number of delivered intervals in `[start_utc, end_utc)` for `zone`."""
    switch = zone.mtu_switch_utc
    pre_seconds = max(0, int((min(end_utc, switch) - start_utc).total_seconds()))
    post_seconds = max(0, int((end_utc - max(start_utc, switch)).total_seconds()))
    pre_slots = pre_seconds // (zone.historical_mtu_minutes * 60)
    post_slots = post_seconds // (zone.current_mtu_minutes * 60)
    return pre_slots + post_slots


def _parse_date(text: str, option: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise PeriodError(f"{option} '{text}' is not a valid date (expected YYYY-MM-DD)") from exc
