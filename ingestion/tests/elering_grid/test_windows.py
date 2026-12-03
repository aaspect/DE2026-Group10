import re
from datetime import UTC, datetime

import pytest

from elering_grid.config import Settings
from elering_grid.windows import WindowError, resolve_window

NOW = datetime(2026, 11, 20, 12, 20, 3, tzinfo=UTC)
SETTINGS = Settings.from_env({"CLICKHOUSE_USER": "pipeline", "CLICKHOUSE_PASSWORD": "pipeline"})


@pytest.mark.parametrize(
    ("mode", "start", "end", "expected_label"),
    [
        pytest.param(
            "actual", None, None, "2026-11-18T12:00:00Z..2026-11-20T12:20:03Z", id="actual-default"
        ),
        pytest.param(
            "plan", None, None, "2026-11-19T12:00:00Z..2026-11-22T12:00:00Z", id="plan-default"
        ),
        pytest.param(
            "actual",
            "2025-10-01",
            "2025-10-31",
            "2025-10-01T00:00:00Z..2025-10-31T23:59:59Z",
            id="actual-backfill",
        ),
        pytest.param(
            "plan",
            "2026-11-20",
            "2026-11-20",
            "2026-11-20T00:00:00Z..2026-11-20T23:59:59Z",
            id="plan-backfill-ending-today",
        ),
    ],
)
def test_resolve_window(mode: str, start: str | None, end: str | None, expected_label: str) -> None:
    assert resolve_window(mode, NOW, start, end, SETTINGS).label() == expected_label


@pytest.mark.parametrize(
    ("start", "end", "expected_message"),
    [
        pytest.param("2026-11-10", "2026-11-01", "is after end date", id="start-after-end"),
        pytest.param("2026-13-01", "2026-13-02", "is not a valid date", id="malformed"),
        pytest.param("2026-11-01", None, "must be given together", id="only-start"),
        pytest.param("2026-11-01", "2099-01-01", "is after today", id="end-in-future"),
    ],
)
def test_resolve_window_rejects_invalid_input(
    start: str | None, end: str | None, expected_message: str
) -> None:
    with pytest.raises(WindowError, match=re.escape(expected_message)):
        resolve_window("actual", NOW, start, end, SETTINGS)


def test_a_backfill_is_split_into_requests_that_cover_it_without_overlap() -> None:
    window = resolve_window("actual", NOW, "2025-10-01", "2025-12-15", SETTINGS)

    parts = window.split(max_days=31)

    assert [part.label() for part in parts] == [
        "2025-10-01T00:00:00Z..2025-10-31T23:59:59Z",
        "2025-11-01T00:00:00Z..2025-12-01T23:59:59Z",
        "2025-12-02T00:00:00Z..2025-12-15T23:59:59Z",
    ]
