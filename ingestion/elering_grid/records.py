"""Checks on provider responses and their flattening into raw grid records.

The provider's field names appear only in the two mappings below. Records, bronze and dbt use
the names on the right-hand side.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from elering_grid.client import InvalidResponseError

TIMESTAMP_FIELD = "timestamp"  # start of the interval, in epoch seconds
ACTUAL_RECORD_KEY_BY_FIELD = {
    "consumption": "consumption_mw",
    "production": "production_mw",
    "production_renewable": "renewable_production_mw",
    "solar_energy_production": "solar_production_mw",
    "losses": "losses_mw",
    "system_balance": "system_balance_mw",
    "ac_balance": "ac_balance_mw",
    "frequency": "frequency_hz",
}
PLAN_RECORD_KEY_BY_FIELD = {
    "consumption": "consumption_mw",
    "production": "production_mw",
}
# The plan feed's series, and the series type each one is stored as.
SERIES_TYPE_BY_PLAN_SERIES = {"plan": "plan", "real": "actual"}


def extract_actual_rows(response: Any) -> list[dict[str, Any]]:
    """Return the rows of one actual-feed response, or raise InvalidResponseError."""
    return _as_rows(_successful_data(response), "data")


def extract_plan_series(response: Any) -> dict[str, list[dict[str, Any]]]:
    """Return the rows of one plan-feed response by series type, or raise InvalidResponseError."""
    data = _successful_data(response)
    if not isinstance(data, dict):
        raise InvalidResponseError("'data' is not a JSON object")
    return {
        series_type: _as_rows(data.get(series), f"data.{series}")
        for series, series_type in SERIES_TYPE_BY_PLAN_SERIES.items()
    }


def validate_rows(rows: Sequence[Mapping[str, Any]], fields: Sequence[str], label: str) -> None:
    """Raise InvalidResponseError unless `rows` can be stored.

    There must be at least one row, every row needs a valid start time, and each of `fields`
    must be present on at least one row. Missing (`null`) values are allowed.
    """
    if not rows:
        raise InvalidResponseError(f"{label} has no intervals")
    if not all(_is_epoch_seconds(row.get(TIMESTAMP_FIELD)) for row in rows):
        raise InvalidResponseError(f"{label} has an interval without a valid '{TIMESTAMP_FIELD}'")
    for name in fields:
        if not any(name in row for row in rows):
            raise InvalidResponseError(f"{label} has no '{name}' field")


def drop_identical_repeats(rows: Sequence[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    """Return validated `rows` with each interval once, in the delivered order.

    The provider delivers some intervals twice with identical content (hourly rows of early
    October 2025, for example); one copy is kept, because the second adds nothing. Copies of one
    interval that differ raise InvalidResponseError: choosing between them would be a guess.
    """
    row_by_start: dict[int, dict[str, Any]] = {}
    for row in rows:
        first = row_by_start.setdefault(row[TIMESTAMP_FIELD], row)
        if first != row:
            raise InvalidResponseError(f"{label} delivers an interval twice with different values")
    return list(row_by_start.values())


def build_actual_records(
    rows: Sequence[Mapping[str, Any]], loaded_at: datetime, run_id: str
) -> list[dict[str, Any]]:
    """One record per delivered row, with values as delivered."""
    formatted_loaded_at = _format_timestamp(loaded_at)
    return [
        {
            "interval_start_utc": _format_epoch(row[TIMESTAMP_FIELD]),
            **_values(row, ACTUAL_RECORD_KEY_BY_FIELD),
            "run_id": run_id,
            "loaded_at": formatted_loaded_at,
        }
        for row in rows
    ]


def build_plan_records(
    series: Mapping[str, Sequence[Mapping[str, Any]]],
    retrieved_at: datetime,
    loaded_at: datetime,
    run_id: str,
) -> list[dict[str, Any]]:
    """One record per delivered row per series; `retrieved_at` identifies the plan version."""
    formatted_retrieved_at = _format_timestamp(retrieved_at)
    formatted_loaded_at = _format_timestamp(loaded_at)
    return [
        {
            "interval_start_utc": _format_epoch(row[TIMESTAMP_FIELD]),
            "series_type": series_type,
            **_values(row, PLAN_RECORD_KEY_BY_FIELD),
            "retrieved_at": formatted_retrieved_at,
            "run_id": run_id,
            "loaded_at": formatted_loaded_at,
        }
        for series_type, rows in series.items()
        for row in rows
    ]


def _successful_data(response: Any) -> Any:
    if not isinstance(response, dict):
        raise InvalidResponseError("response is not a JSON object")
    if response.get("success") is not True:
        raise InvalidResponseError("provider did not report success")
    return response.get("data")


def _as_rows(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise InvalidResponseError(f"'{label}' is not a list of JSON objects")
    return value


def _is_epoch_seconds(value: Any) -> bool:
    # bool is a subclass of int, so `true` would otherwise pass as the timestamp 1.
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _values(row: Mapping[str, Any], record_key_by_field: Mapping[str, str]) -> dict[str, Any]:
    return {record_key: row.get(name) for name, record_key in record_key_by_field.items()}


def _format_epoch(epoch_seconds: int) -> str:
    return _format_timestamp(datetime.fromtimestamp(epoch_seconds, UTC))


def _format_timestamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
