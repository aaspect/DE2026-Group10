"""Validation of Elering price responses and construction of raw bronze records."""

import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from elering_prices.client import InvalidResponseError
from elering_prices.config import BiddingZone
from elering_prices.periods import expected_interval_count


def validate_and_build_records(
    response: Any,
    zones: Sequence[BiddingZone],
    chunk_start: datetime,
    chunk_end: datetime,
    mode: str,
    loaded_at: datetime,
    run_id: str,
) -> list[dict[str, Any]]:
    """Validate an Elering chunk response and return flattened raw price records.

    Raises InvalidResponseError if any configured zone is missing, incomplete, contains invalid
    timestamps/prices, or has duplicate intervals.
    """
    data = _extract_data(response)
    formatted_loaded_at = _format_timestamp(loaded_at)
    records: list[dict[str, Any]] = []
    for zone in zones:
        records.extend(
            _build_zone_records(
                data, zone, chunk_start, chunk_end, mode, formatted_loaded_at, run_id
            )
        )
    return records


def _extract_data(response: Any) -> dict[str, Any]:
    if not isinstance(response, dict):
        raise InvalidResponseError("response is not a JSON object")
    if response.get("success") is not True:
        raise InvalidResponseError("provider response did not report success=true")
    data = response.get("data")
    if not isinstance(data, dict) or not data:
        raise InvalidResponseError("response has no non-empty 'data' object")
    return data


def _build_zone_records(
    data: dict[str, Any],
    zone: BiddingZone,
    chunk_start: datetime,
    chunk_end: datetime,
    mode: str,
    formatted_loaded_at: str,
    run_id: str,
) -> list[dict[str, Any]]:
    zone_key = zone.code.lower()
    items = data.get(zone_key)
    if not isinstance(items, list) or not items:
        raise InvalidResponseError(f"zone '{zone_key}': missing or empty price list")

    expected = expected_interval_count(chunk_start, chunk_end, zone)
    if len(items) != expected:
        raise InvalidResponseError(
            f"zone '{zone_key}': received {len(items)} intervals, expected {expected}"
        )

    seen_timestamps: set[int] = set()
    zone_records: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        timestamp, interval_start, price = _validate_item(
            item, zone_key, index, chunk_start, chunk_end
        )
        if timestamp in seen_timestamps:
            raise InvalidResponseError(
                f"zone '{zone_key}': duplicate timestamp {_format_timestamp(interval_start)}"
            )
        seen_timestamps.add(timestamp)
        zone_records.append(
            {
                "zone_code": zone_key,
                "interval_start_utc": _format_timestamp(interval_start),
                "price_eur_mwh": price,
                "mode": mode,
                "run_id": run_id,
                "loaded_at": formatted_loaded_at,
            }
        )
    return zone_records


def _validate_item(
    item: Any,
    zone_key: str,
    index: int,
    chunk_start: datetime,
    chunk_end: datetime,
) -> tuple[int, datetime, int | float]:
    if not isinstance(item, dict):
        raise InvalidResponseError(f"zone '{zone_key}': item #{index} is not an object")

    timestamp = item.get("timestamp")
    if not isinstance(timestamp, int) or isinstance(timestamp, bool):
        raise InvalidResponseError(f"zone '{zone_key}': item #{index} has invalid timestamp")
    try:
        interval_start = datetime.fromtimestamp(timestamp, tz=UTC)
    except (OSError, OverflowError, ValueError) as exc:
        raise InvalidResponseError(
            f"zone '{zone_key}': item #{index} timestamp {timestamp} cannot be parsed"
        ) from exc
    if not (chunk_start <= interval_start < chunk_end):
        raise InvalidResponseError(
            f"zone '{zone_key}': timestamp {_format_timestamp(interval_start)} is outside "
            f"requested window [{_format_timestamp(chunk_start)}, {_format_timestamp(chunk_end)})"
        )

    price = item.get("price")
    is_number = isinstance(price, int | float) and not isinstance(price, bool)
    if not is_number or not math.isfinite(price):
        raise InvalidResponseError(f"zone '{zone_key}': item #{index} has invalid price")
    return timestamp, interval_start, price


def _format_timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
