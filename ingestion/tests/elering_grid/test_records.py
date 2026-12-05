import copy
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from elering_grid.client import InvalidResponseError
from elering_grid.records import (
    ACTUAL_RECORD_KEY_BY_FIELD,
    PLAN_RECORD_KEY_BY_FIELD,
    build_actual_records,
    build_plan_records,
    drop_identical_repeats,
    extract_actual_rows,
    extract_plan_series,
    validate_rows,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
RETRIEVED_AT = datetime(2026, 11, 20, 12, 20, 3, tzinfo=UTC)
LOADED_AT = datetime(2026, 11, 20, 12, 20, 5, tzinfo=UTC)
RUN_ID = "3f2c9a8e-5b1d-4c47-9e0a-2d6f8b7c1a90"
ACTUAL_FIELDS = list(ACTUAL_RECORD_KEY_BY_FIELD)
PLAN_FIELDS = list(PLAN_RECORD_KEY_BY_FIELD)


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def test_build_actual_records_keeps_every_delivered_row() -> None:
    rows = extract_actual_rows(load_fixture("system.json"))
    validate_rows(rows, ACTUAL_FIELDS, "the actual feed")

    records = build_actual_records(rows, LOADED_AT, RUN_ID)

    assert len(records) == len(rows)
    assert all(
        list(record)
        == ["interval_start_utc", *ACTUAL_RECORD_KEY_BY_FIELD.values(), "run_id", "loaded_at"]
        for record in records
    )
    first_start = datetime.fromtimestamp(rows[0]["timestamp"], UTC)
    assert records[0]["interval_start_utc"] == first_start.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert records[0]["run_id"] == RUN_ID
    assert records[0]["loaded_at"] == "2026-11-20T12:20:05Z"
    # Values are stored as delivered, and rows with only the frequency filled are kept.
    for name, record_key in ACTUAL_RECORD_KEY_BY_FIELD.items():
        assert [record[record_key] for record in records] == [row.get(name) for row in rows]
    assert any(
        record["consumption_mw"] is None and record["frequency_hz"] is not None
        for record in records
    )


def test_build_plan_records_stores_both_series_with_the_retrieval_time() -> None:
    response = load_fixture("system_with_plan.json")
    series = extract_plan_series(response)
    for rows in series.values():
        validate_rows(rows, PLAN_FIELDS, "the plan feed")

    records = build_plan_records(series, RETRIEVED_AT, LOADED_AT, RUN_ID)

    assert list(records[0]) == [
        "interval_start_utc",
        "series_type",
        "consumption_mw",
        "production_mw",
        "retrieved_at",
        "run_id",
        "loaded_at",
    ]
    # The provider's "real" series is stored as `actual`.
    stored = {
        series_type: [r["consumption_mw"] for r in records if r["series_type"] == series_type]
        for series_type in ("plan", "actual")
    }
    assert stored == {
        "plan": [row.get("consumption") for row in response["data"]["plan"]],
        "actual": [row.get("consumption") for row in response["data"]["real"]],
    }
    assert {record["retrieved_at"] for record in records} == {"2026-11-20T12:20:03Z"}


def report_failure(response: dict[str, Any]) -> Any:
    response["success"] = False
    return response


def wrap_in_list(response: dict[str, Any]) -> Any:
    return [response]


def remove_data(response: dict[str, Any]) -> Any:
    del response["data"]
    return response


def empty_data(response: dict[str, Any]) -> Any:
    response["data"] = []
    return response


def remove_one_timestamp(response: dict[str, Any]) -> Any:
    del response["data"][1]["timestamp"]
    return response


def remove_a_field_everywhere(response: dict[str, Any]) -> Any:
    for row in response["data"]:
        del row["solar_energy_production"]
    return response


@pytest.mark.parametrize(
    "mutate",
    [
        report_failure,
        wrap_in_list,
        remove_data,
        empty_data,
        remove_one_timestamp,
        remove_a_field_everywhere,
    ],
)
def test_invalid_actual_responses_are_rejected(mutate: Callable[[dict[str, Any]], Any]) -> None:
    response = mutate(copy.deepcopy(load_fixture("system.json")))

    with pytest.raises(InvalidResponseError):
        validate_rows(extract_actual_rows(response), ACTUAL_FIELDS, "the actual feed")


def test_plan_response_without_the_actual_series_is_rejected() -> None:
    response = load_fixture("system_with_plan.json")
    del response["data"]["real"]

    with pytest.raises(InvalidResponseError):
        extract_plan_series(response)


def test_identical_repeats_of_an_interval_are_stored_once() -> None:
    first = {"timestamp": 1759276800, "consumption": 950.0, "production": 800.0}
    second = {"timestamp": 1759280400, "consumption": 960.0, "production": None}

    rows = drop_identical_repeats([first, dict(first), second, dict(second)], "the actual feed")

    assert rows == [first, second]


def test_repeats_of_an_interval_with_different_values_are_rejected() -> None:
    first = {"timestamp": 1759276800, "consumption": 950.0, "production": 800.0}
    conflicting = {"timestamp": 1759276800, "consumption": 951.0, "production": 800.0}

    with pytest.raises(InvalidResponseError, match="twice with different values"):
        drop_identical_repeats([first, conflicting], "the actual feed")
