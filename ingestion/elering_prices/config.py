"""Settings from the environment and bidding zones from the TOML file."""

import math
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "ELERING_PRICES_URL": "https://dashboard.elering.ee/api/nps/price",
    "ELERING_CHUNK_DAYS": "31",
    "ELERING_MAX_ATTEMPTS": "3",
    "ELERING_RETRY_BASE_SECONDS": "2",
    "ELERING_TIMEOUT_SECONDS": "30",
    "ELERING_OUTPUT_DIR": "output/elering_prices",
    "ELERING_ZONES_FILE": "elering_prices/bidding_zones.toml",
    "ELERING_DESTINATION": "warehouse",
    "CLICKHOUSE_URL": "http://localhost:8123",
}
PROVIDER_MAX_CHUNK_DAYS = 365
DESTINATIONS = ("warehouse", "file", "both")

ZONE_KEYS = (
    "code",
    "name",
    "historical_mtu_minutes",
    "current_mtu_minutes",
    "valid_from",
    "mtu_switch_utc",
)
ZONE_CODE_PATTERN = re.compile(r"[A-Z]{2}")


class ConfigError(Exception):
    """Settings, bidding zones, or arguments are invalid, so the job must not start."""


@dataclass(frozen=True)
class BiddingZone:
    code: str
    name: str
    historical_mtu_minutes: int
    current_mtu_minutes: int
    valid_from: datetime
    mtu_switch_utc: datetime


@dataclass(frozen=True)
class Settings:
    prices_url: str
    chunk_days: int
    max_attempts: int
    retry_base_seconds: float
    timeout_seconds: float
    output_dir: Path
    zones_file: Path
    destination: str
    clickhouse_url: str
    clickhouse_user: str | None
    clickhouse_password: str | None = field(repr=False)

    @property
    def writes_warehouse(self) -> bool:
        return self.destination in ("warehouse", "both")

    @property
    def writes_file(self) -> bool:
        return self.destination in ("file", "both")

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None, *, destination: str | None = None
    ) -> Self:
        """Read settings from `environ`, or from the process environment and `.env` if omitted.

        `destination` overrides ELERING_DESTINATION.
        """
        if environ is None:
            load_dotenv(PROJECT_DIR / ".env", override=False)
            environ = os.environ
        settings = cls(
            prices_url=_read_url(environ, "ELERING_PRICES_URL"),
            chunk_days=_read_int(environ, "ELERING_CHUNK_DAYS", maximum=PROVIDER_MAX_CHUNK_DAYS),
            max_attempts=_read_int(environ, "ELERING_MAX_ATTEMPTS"),
            retry_base_seconds=_read_seconds(
                environ, "ELERING_RETRY_BASE_SECONDS", zero_allowed=True
            ),
            timeout_seconds=_read_seconds(environ, "ELERING_TIMEOUT_SECONDS", zero_allowed=False),
            output_dir=_read_path(environ, "ELERING_OUTPUT_DIR"),
            zones_file=_read_path(environ, "ELERING_ZONES_FILE"),
            destination=_read_destination(environ, destination),
            clickhouse_url=_read_url(environ, "CLICKHOUSE_URL"),
            clickhouse_user=_read_optional(environ, "CLICKHOUSE_USER"),
            clickhouse_password=_read_optional(environ, "CLICKHOUSE_PASSWORD"),
        )
        has_credentials = settings.clickhouse_user and settings.clickhouse_password
        if settings.writes_warehouse and not has_credentials:
            raise ConfigError(
                "CLICKHOUSE_USER and CLICKHOUSE_PASSWORD must be set when the destination "
                "includes warehouse"
            )
        return settings


def load_bidding_zones(path: Path) -> list[BiddingZone]:
    try:
        with path.open("rb") as file:
            document = tomllib.load(file)
    except OSError as exc:
        raise ConfigError(f"bidding zones file {path} cannot be read: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"bidding zones file {path} is not valid TOML: {exc}") from exc

    entries = document.get("zones")
    if not isinstance(entries, list) or not entries:
        raise ConfigError(f"bidding zones file {path} has no [[zones]] entries")

    zones: list[BiddingZone] = []
    seen_codes: set[str] = set()
    for position, entry in enumerate(entries, start=1):
        zone = _parse_zone(entry, position)
        if zone.code in seen_codes:
            raise ConfigError(f"zone '{zone.code}': duplicate code")
        seen_codes.add(zone.code)
        zones.append(zone)
    return zones


def _parse_zone(entry: Any, position: int) -> BiddingZone:
    if not isinstance(entry, dict):
        raise ConfigError(f"zone #{position}: must be a [[zones]] table")
    label = _entry_label(entry, position)

    unknown_keys = sorted(set(entry) - set(ZONE_KEYS))
    if unknown_keys:
        raise ConfigError(f"{label}: unknown key '{unknown_keys[0]}'")

    code = _require_text(entry, "code", label)
    if not ZONE_CODE_PATTERN.fullmatch(code):
        raise ConfigError(f"{label}: 'code' must match {ZONE_CODE_PATTERN.pattern}")

    valid_from = _require_utc_timestamp(entry, "valid_from", label)
    mtu_switch_utc = _require_utc_timestamp(entry, "mtu_switch_utc", label)
    if valid_from >= mtu_switch_utc:
        raise ConfigError(f"{label}: 'valid_from' must be before 'mtu_switch_utc'")

    return BiddingZone(
        code=code,
        name=_require_text(entry, "name", label),
        historical_mtu_minutes=_require_mtu(entry, "historical_mtu_minutes", label),
        current_mtu_minutes=_require_mtu(entry, "current_mtu_minutes", label),
        valid_from=valid_from,
        mtu_switch_utc=mtu_switch_utc,
    )


def _entry_label(entry: dict[str, Any], position: int) -> str:
    code = entry.get("code")
    if isinstance(code, str) and code:
        return f"zone '{code}'"
    return f"zone #{position}"


def _require_value(entry: dict[str, Any], key: str, label: str) -> Any:
    if key not in entry:
        raise ConfigError(f"{label}: missing required key '{key}'")
    return entry[key]


def _require_text(entry: dict[str, Any], key: str, label: str) -> str:
    value = _require_value(entry, key, label)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{label}: '{key}' must be a non-empty string")
    return value


def _require_mtu(entry: dict[str, Any], key: str, label: str) -> int:
    value = _require_value(entry, key, label)
    is_int = isinstance(value, int) and not isinstance(value, bool)
    if not is_int or value <= 0 or 60 % value != 0:
        raise ConfigError(f"{label}: '{key}' must be a positive divisor of 60")
    return value


def _require_utc_timestamp(entry: dict[str, Any], key: str, label: str) -> datetime:
    value = _require_value(entry, key, label)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{label}: '{key}' must be a valid ISO-8601 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ConfigError(f"{label}: '{key}' must be a valid ISO-8601 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ConfigError(f"{label}: '{key}' must be a valid ISO-8601 UTC timestamp")
    return parsed.astimezone(UTC)


def _read(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, DEFAULTS[name]).strip()
    if not value:
        raise ConfigError(f"{name} must not be empty")
    return value


def _read_optional(environ: Mapping[str, str], name: str) -> str | None:
    return environ.get(name, "").strip() or None


def _read_destination(environ: Mapping[str, str], override: str | None) -> str:
    value = _read(environ, "ELERING_DESTINATION") if override is None else override
    if value not in DESTINATIONS:
        raise ConfigError(
            f"ELERING_DESTINATION must be one of {', '.join(DESTINATIONS)}, got '{value}'"
        )
    return value


def _read_url(environ: Mapping[str, str], name: str) -> str:
    value = _read(environ, name)
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ConfigError(f"{name} must be an http(s) URL, got '{value}'")
    return value


def _read_int(environ: Mapping[str, str], name: str, maximum: int | None = None) -> int:
    raw_value = _read(environ, name)
    allowed = "1 or more" if maximum is None else f"from 1 to {maximum}"
    try:
        value = int(raw_value)
    except ValueError:
        value = 0
    if value < 1 or (maximum is not None and value > maximum):
        raise ConfigError(f"{name} must be a whole number, {allowed}, got '{raw_value}'")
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


def _read_path(environ: Mapping[str, str], name: str) -> Path:
    path = Path(_read(environ, name)).expanduser()
    return path if path.is_absolute() else PROJECT_DIR / path
