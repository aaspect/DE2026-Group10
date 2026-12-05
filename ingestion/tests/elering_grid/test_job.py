import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from elering_grid.client import FetchError
from elering_grid.config import Settings
from elering_grid.job import run_job
from elering_grid.windows import resolve_window

FIXTURES_DIR = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 11, 20, 12, 20, 3, tzinfo=UTC)
RUN_ID = "3f2c9a8e-5b1d-4c47-9e0a-2d6f8b7c1a90"
SETTINGS = Settings.from_env({"CLICKHOUSE_USER": "pipeline", "CLICKHOUSE_PASSWORD": "pipeline"})


class RecordingInsert:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[dict[str, Any]]]] = []

    def __call__(self, mode: str, rows: list[dict[str, Any]]) -> None:
        self.calls.append((mode, rows))


def test_a_plan_run_is_inserted_with_one_statement() -> None:
    response = json.loads((FIXTURES_DIR / "system_with_plan.json").read_text(encoding="utf-8"))
    insert = RecordingInsert()
    window = resolve_window("plan", NOW, None, None, SETTINGS)

    report = run_job(
        "plan",
        window,
        SETTINGS,
        run_id=RUN_ID,
        now=NOW,
        fetch=lambda url, params: response,
        insert=insert,
    )

    assert report.outcome == "success"
    assert report.bronze_table == "bronze.elering_system_plan"
    [(mode, rows)] = insert.calls
    assert mode == "plan"
    assert report.record_count == len(rows)
    assert len(rows) == len(response["data"]["plan"]) + len(response["data"]["real"])
    assert set(rows[0]) == {"record", "run_id", "retrieved_at", "loaded_at"}
    assert {row["retrieved_at"] for row in rows} == {"2026-11-20T12:20:03Z"}


def test_a_backfill_with_a_failed_request_stores_nothing() -> None:
    response = json.loads((FIXTURES_DIR / "system.json").read_text(encoding="utf-8"))
    requested: list[Mapping[str, str]] = []

    def fetch(url: str, params: Mapping[str, str]) -> Any:
        requested.append(params)
        if len(requested) == 2:
            raise FetchError("HTTP 503 after 3 attempts")
        return response

    insert = RecordingInsert()
    window = resolve_window("actual", NOW, "2025-10-01", "2025-12-15", SETTINGS)

    report = run_job("actual", window, SETTINGS, run_id=RUN_ID, now=NOW, fetch=fetch, insert=insert)

    assert report.outcome == "failure"
    assert report.failure == "reason=HTTP 503 after 3 attempts"
    assert insert.calls == []
