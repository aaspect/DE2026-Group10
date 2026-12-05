"""The UTC time window one run captures, and its split into provider requests."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from elering_grid.config import ConfigError, Settings

# The provider treats `end` as inclusive, so a request ends just before the next one starts.
REQUEST_GAP = timedelta(milliseconds=1)


class WindowError(ConfigError):
    """The mode and dates given on the command line do not describe a valid window."""


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime  # inclusive

    def label(self) -> str:
        return f"{_format(self.start)}..{_format(self.end)}"

    def split(self, max_days: int) -> list["Window"]:
        """Cut the window into consecutive requests of at most `max_days` days each."""
        step = timedelta(days=max_days)
        parts = []
        part_start = self.start
        while part_start <= self.end:
            part_end = min(part_start + step - REQUEST_GAP, self.end)
            parts.append(Window(part_start, part_end))
            part_start += step
        return parts


def resolve_window(
    mode: str, now: datetime, start: str | None, end: str | None, settings: Settings
) -> Window:
    """Work out the window a run captures. `now` is the current UTC time."""
    if start is not None or end is not None:
        return _explicit_window(now.date(), start, end)
    current_hour = now.replace(minute=0, second=0, microsecond=0)
    if mode == "actual":
        return Window(current_hour - timedelta(hours=settings.actual_lookback_hours), now)
    if mode == "plan":
        return Window(
            current_hour - timedelta(hours=settings.plan_lookback_hours),
            current_hour + timedelta(hours=settings.plan_lookahead_hours),
        )
    raise WindowError(f"unknown mode '{mode}'")


def _explicit_window(today: date, start: str | None, end: str | None) -> Window:
    if start is None or end is None:
        raise WindowError("--start-date and --end-date must be given together")
    start_date = _parse_date(start, "--start-date")
    end_date = _parse_date(end, "--end-date")
    if start_date > end_date:
        raise WindowError(f"start date {start_date} is after end date {end_date}")
    if end_date > today:
        raise WindowError(f"end date {end_date} is after today ({today} UTC)")
    first_moment = datetime.combine(start_date, time.min, tzinfo=UTC)
    next_day = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=UTC)
    return Window(first_moment, next_day - REQUEST_GAP)


def _parse_date(text: str, option: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise WindowError(f"{option} '{text}' is not a valid date (expected YYYY-MM-DD)") from exc


def _format(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
