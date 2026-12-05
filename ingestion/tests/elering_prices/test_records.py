import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from elering_prices.client import InvalidResponseError
from elering_prices.config import BiddingZone
from elering_prices.records import validate_and_build_records

ZONES = [
    BiddingZone(
        code=code,
        name=name,
        historical_mtu_minutes=60,
        current_mtu_minutes=15,
        valid_from=datetime(1970, 1, 1, 0, 0, tzinfo=UTC),
        mtu_switch_utc=datetime(2025, 9, 30, 22, 0, tzinfo=UTC),
    )
    for code, name in (("EE", "Estonia"), ("FI", "Finland"))
]
CHUNK_START = datetime(2026, 11, 22, 22, 0, tzinfo=UTC)
CHUNK_END = datetime(2026, 11, 22, 23, 0, tzinfo=UTC)  # 4 x 15-min slots
LOADED_AT = datetime(2026, 11, 22, 12, 30, 5, tzinfo=UTC)
RUN_ID = "3f2c9a8e-5b1d-4c47-9e0a-2d6f8b7c1a90"


def valid_zone_items(prices: list[float | int] | None = None) -> list[dict[str, Any]]:
    slot_prices = prices if prices is not None else [-25.5, 0, 42.15, 98.95]
    return [
        {
            "timestamp": int((CHUNK_START + timedelta(minutes=15 * index)).timestamp()),
            "price": price,
        }
        for index, price in enumerate(slot_prices)
    ]


def valid_response() -> dict[str, Any]:
    return {"success": True, "data": {"ee": valid_zone_items(), "fi": valid_zone_items()}}


def test_valid_response_builds_records_preserving_negative_zero_and_lowercase_zone() -> None:
    records = validate_and_build_records(
        valid_response(), ZONES, CHUNK_START, CHUNK_END, "daily", LOADED_AT, RUN_ID
    )

    assert len(records) == 8
    assert records[0] == {
        "zone_code": "ee",
        "interval_start_utc": "2026-11-22T22:00:00Z",
        "price_eur_mwh": -25.5,
        "mode": "daily",
        "run_id": RUN_ID,
        "loaded_at": "2026-11-22T12:30:05Z",
    }
    assert records[1]["price_eur_mwh"] == 0
    assert {record["zone_code"] for record in records} == {"ee", "fi"}


@pytest.mark.parametrize(
    ("mutator", "expected_message"),
    [
        pytest.param(lambda _: ["not", "a", "dict"], "JSON object", id="non-dict"),
        pytest.param(lambda r: r | {"success": False}, "success", id="success-false"),
        pytest.param(lambda r: {"success": True, "data": {}}, "data", id="empty-data"),
        pytest.param(
            lambda r: {"success": True, "data": {"ee": r["data"]["ee"]}},
            "fi",
            id="missing-zone",
        ),
        pytest.param(
            lambda r: {"success": True, "data": r["data"] | {"fi": []}},
            "fi",
            id="empty-zone-list",
        ),
        pytest.param(
            lambda r: {"success": True, "data": r["data"] | {"ee": r["data"]["ee"][:-1]}},
            "expected 4",
            id="wrong-slot-count",
        ),
        pytest.param(
            lambda r: {
                "success": True,
                "data": r["data"]
                | {
                    "ee": [
                        r["data"]["ee"][0],
                        r["data"]["ee"][0],
                        r["data"]["ee"][2],
                        r["data"]["ee"][3],
                    ]
                },
            },
            "duplicate",
            id="duplicate-timestamp",
        ),
        pytest.param(
            lambda r: {
                "success": True,
                "data": r["data"]
                | {
                    "ee": [
                        {"timestamp": int(CHUNK_END.timestamp()), "price": 10.0},
                        *r["data"]["ee"][1:],
                    ]
                },
            },
            "outside",
            id="timestamp-outside-window",
        ),
        pytest.param(
            lambda r: {
                "success": True,
                "data": r["data"]
                | {"ee": [{"timestamp": True, "price": 10.0}, *r["data"]["ee"][1:]]},
            },
            "timestamp",
            id="bool-timestamp",
        ),
        pytest.param(
            lambda r: {
                "success": True,
                "data": r["data"]
                | {"ee": [r["data"]["ee"][0] | {"price": True}, *r["data"]["ee"][1:]]},
            },
            "price",
            id="bool-price",
        ),
        pytest.param(
            lambda r: {
                "success": True,
                "data": r["data"]
                | {"ee": [r["data"]["ee"][0] | {"price": math.nan}, *r["data"]["ee"][1:]]},
            },
            "price",
            id="nan-price",
        ),
        pytest.param(
            lambda r: {
                "success": True,
                "data": r["data"]
                | {"ee": [r["data"]["ee"][0] | {"price": "42.0"}, *r["data"]["ee"][1:]]},
            },
            "price",
            id="string-price",
        ),
    ],
)
def test_invalid_response_is_rejected(mutator: Any, expected_message: str) -> None:
    bad_response = mutator(valid_response())

    with pytest.raises(InvalidResponseError, match=expected_message):
        validate_and_build_records(
            bad_response, ZONES, CHUNK_START, CHUNK_END, "daily", LOADED_AT, RUN_ID
        )
