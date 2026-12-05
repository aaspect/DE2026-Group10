"""Settings from the environment."""

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "ELERING_GRID_ACTUAL_URL": "https://dashboard.elering.ee/api/system",
    "ELERING_GRID_PLAN_URL": "https://dashboard.elering.ee/api/system/with-plan",
    "ELERING_GRID_ACTUAL_LOOKBACK_HOURS": "48",
    "ELERING_GRID_PLAN_LOOKBACK_HOURS": "24",
    "ELERING_GRID_PLAN_LOOKAHEAD_HOURS": "48",
    "ELERING_GRID_MAX_DAYS_PER_REQUEST": "31",
    "ELERING_GRID_MAX_ATTEMPTS": "3",
    "ELERING_GRID_RETRY_BASE_SECONDS": "2",
    "ELERING_GRID_TIMEOUT_SECONDS": "120",
    "CLICKHOUSE_URL": "http://localhost:8123",
}


class ConfigError(Exception):
    """Settings or arguments are invalid, so the job must not start."""


@dataclass(frozen=True)
class Settings:
    actual_url: str
    plan_url: str
    actual_lookback_hours: int
    plan_lookback_hours: int
    plan_lookahead_hours: int
    max_days_per_request: int
    max_attempts: int
    retry_base_seconds: float
    timeout_seconds: float
    clickhouse_url: str
    clickhouse_user: str
    clickhouse_password: str = field(repr=False)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Self:
        """Read settings from `environ`, or from the process environment and `.env` if omitted."""
        if environ is None:
            load_dotenv(PROJECT_DIR / ".env", override=False)
            environ = os.environ
        return cls(
            actual_url=_read_url(environ, "ELERING_GRID_ACTUAL_URL"),
            plan_url=_read_url(environ, "ELERING_GRID_PLAN_URL"),
            actual_lookback_hours=_read_int(environ, "ELERING_GRID_ACTUAL_LOOKBACK_HOURS"),
            plan_lookback_hours=_read_int(environ, "ELERING_GRID_PLAN_LOOKBACK_HOURS"),
            plan_lookahead_hours=_read_int(environ, "ELERING_GRID_PLAN_LOOKAHEAD_HOURS"),
            max_days_per_request=_read_int(environ, "ELERING_GRID_MAX_DAYS_PER_REQUEST"),
            max_attempts=_read_int(environ, "ELERING_GRID_MAX_ATTEMPTS"),
            retry_base_seconds=_read_seconds(
                environ, "ELERING_GRID_RETRY_BASE_SECONDS", zero_allowed=True
            ),
            timeout_seconds=_read_seconds(
                environ, "ELERING_GRID_TIMEOUT_SECONDS", zero_allowed=False
            ),
            clickhouse_url=_read_url(environ, "CLICKHOUSE_URL"),
            clickhouse_user=_read_required(environ, "CLICKHOUSE_USER"),
            clickhouse_password=_read_required(environ, "CLICKHOUSE_PASSWORD"),
        )


def _read(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, DEFAULTS[name]).strip()
    if not value:
        raise ConfigError(f"{name} must not be empty")
    return value


def _read_required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} must be set: the job loads into the warehouse")
    return value


def _read_url(environ: Mapping[str, str], name: str) -> str:
    value = _read(environ, name)
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ConfigError(f"{name} must be an http(s) URL, got '{value}'")
    return value


def _read_int(environ: Mapping[str, str], name: str) -> int:
    raw_value = _read(environ, name)
    try:
        value = int(raw_value)
    except ValueError:
        value = 0
    if value < 1:
        raise ConfigError(f"{name} must be a whole number, 1 or more, got '{raw_value}'")
    return value


def _read_seconds(environ: Mapping[str, str], name: str, *, zero_allowed: bool) -> float:
    raw_value = _read(environ, name)
    try:
        value = float(raw_value)
    except ValueError:
        value = math.nan
    minimum_met = value >= 0 if zero_allowed else value > 0
    if not math.isfinite(value) or not minimum_met:
        allowed = "0 or more" if zero_allowed else "greater than 0"
        raise ConfigError(f"{name} must be a number {allowed}, got '{raw_value}'")
    return value
