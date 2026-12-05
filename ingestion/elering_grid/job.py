"""One run of the job: fetch the window, validate it, then insert it into bronze."""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from elering_grid.bronze import BRONZE_TABLES, BronzeLoadError, build_bronze_rows
from elering_grid.client import FetchError, InvalidResponseError, build_params
from elering_grid.config import Settings
from elering_grid.records import (
    ACTUAL_RECORD_KEY_BY_FIELD,
    PLAN_RECORD_KEY_BY_FIELD,
    SERIES_TYPE_BY_PLAN_SERIES,
    build_actual_records,
    build_plan_records,
    drop_identical_repeats,
    extract_actual_rows,
    extract_plan_series,
    validate_rows,
)
from elering_grid.windows import Window

logger = logging.getLogger(__name__)

Fetch = Callable[[str, Mapping[str, str]], Any]
Insert = Callable[[str, list[dict[str, Any]]], None]


@dataclass
class RunReport:
    run_id: str
    mode: str
    window: Window | None
    record_count: int = 0
    first_interval: str | None = None
    last_interval: str | None = None
    bronze_table: str | None = None
    outcome: Literal["success", "failure"] = "failure"
    failure: str | None = None


def run_job(
    mode: str,
    window: Window,
    settings: Settings,
    *,
    run_id: str,
    now: datetime,
    fetch: Fetch,
    insert: Insert,
) -> RunReport:
    """Capture `window` from the feed of `mode` and insert the run into its bronze table.

    Nothing is stored unless every request succeeded and the combined response is valid.
    """
    report = RunReport(run_id, mode, window)
    retrieved_at = now.replace(microsecond=0)
    try:
        if mode == "actual":
            rows = _fetch_actual(window, settings, fetch)
            loaded_at = datetime.now(UTC).replace(microsecond=0)
            records = build_actual_records(rows, loaded_at, run_id)
        else:
            series = _fetch_plan(window, settings, fetch)
            loaded_at = datetime.now(UTC).replace(microsecond=0)
            records = build_plan_records(series, retrieved_at, loaded_at, run_id)
        insert(mode, build_bronze_rows(mode, records))
    except (FetchError, InvalidResponseError, BronzeLoadError) as exc:
        report.failure = f"reason={exc}"
        return report
    intervals = [record["interval_start_utc"] for record in records]
    report.record_count = len(records)
    report.first_interval = min(intervals)
    report.last_interval = max(intervals)
    report.bronze_table = BRONZE_TABLES[mode][0]
    report.outcome = "success"
    logger.info("inserted %d records into %s", len(records), report.bronze_table)
    return report


def format_report(report: RunReport) -> str:
    lines = [
        f"run_id: {report.run_id}",
        f"mode: {report.mode}",
        f"window: {report.window.label() if report.window else 'none'}",
        f"records: {report.record_count}",
        f"first_interval: {report.first_interval or 'none'}",
        f"last_interval: {report.last_interval or 'none'}",
        f"bronze_table: {report.bronze_table or 'none'}",
        f"outcome: {report.outcome}",
    ]
    if report.outcome == "failure":
        lines.append(f"failure: {report.failure}")
    return "\n".join(lines)


def _fetch_actual(window: Window, settings: Settings, fetch: Fetch) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for part in window.split(settings.max_days_per_request):
        logger.info("fetching actual grid data for %s", part.label())
        rows.extend(extract_actual_rows(fetch(settings.actual_url, build_params(part))))
    validate_rows(rows, list(ACTUAL_RECORD_KEY_BY_FIELD), "the actual feed")
    return _without_repeats(rows, "the actual feed")


def _fetch_plan(
    window: Window, settings: Settings, fetch: Fetch
) -> dict[str, list[dict[str, Any]]]:
    series: dict[str, list[dict[str, Any]]] = {
        series_type: [] for series_type in SERIES_TYPE_BY_PLAN_SERIES.values()
    }
    for part in window.split(settings.max_days_per_request):
        logger.info("fetching the grid plan for %s", part.label())
        delivered = extract_plan_series(fetch(settings.plan_url, build_params(part)))
        for series_type, rows in delivered.items():
            series[series_type].extend(rows)
    for series_type, rows in series.items():
        label = f"the plan feed's {series_type} series"
        validate_rows(rows, list(PLAN_RECORD_KEY_BY_FIELD), label)
        series[series_type] = _without_repeats(rows, label)
    return series


def _without_repeats(rows: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    kept = drop_identical_repeats(rows, label)
    if len(kept) < len(rows):
        logger.info("%s delivered %d identical repeats; stored once", label, len(rows) - len(kept))
    return kept
