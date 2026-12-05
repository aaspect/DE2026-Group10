"""One run of the Elering prices job: fetch, validate, then insert into bronze and/or write file."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from elering_prices.bronze import BRONZE_TABLE, BronzeLoadError, build_bronze_rows
from elering_prices.client import FetchError, InvalidResponseError
from elering_prices.config import PROJECT_DIR, BiddingZone, Settings
from elering_prices.output import output_file_name, prepare_output_dir, write_records
from elering_prices.periods import Period, split_chunks
from elering_prices.records import validate_and_build_records

logger = logging.getLogger(__name__)

Fetch = Callable[[datetime, datetime], Any]
Insert = Callable[[list[dict[str, Any]]], None]


@dataclass
class RunReport:
    run_id: str
    mode: str
    period: Period | None
    zone_count: int
    destination: str
    record_count: int = 0
    bronze_table: str | None = None
    output_file: Path | None = None
    outcome: Literal["success", "failure"] = "failure"
    failure: str | None = None


def run_job(
    mode: str,
    period: Period,
    settings: Settings,
    zones: Sequence[BiddingZone],
    *,
    run_id: str,
    now: datetime,
    fetch: Fetch,
    insert: Insert,
) -> RunReport:
    """Capture `period` for every configured zone, then store the run where `settings` says.

    Long backfill spans are fetched in contiguous chunks and loaded in one atomic bronze insert
    and/or one local JSONL file. Nothing is stored if any chunk fails or duplicates an interval.
    """
    loaded_at = now.astimezone(UTC).replace(microsecond=0)
    report = RunReport(
        run_id=run_id,
        mode=mode,
        period=period,
        zone_count=len(zones),
        destination=settings.destination,
    )
    try:
        if settings.writes_file:
            prepare_output_dir(settings.output_dir)
        records = _fetch_all_chunks(mode, period, settings, zones, loaded_at, run_id, fetch)
        _store_records(records, report, settings, loaded_at, insert)
    except (FetchError, InvalidResponseError, BronzeLoadError, OSError) as exc:
        report.failure = f"reason={exc}"
    else:
        report.record_count = len(records)
        report.outcome = "success"
    return report


def format_report(report: RunReport) -> str:
    lines = [
        f"run_id: {report.run_id}",
        f"mode: {report.mode}",
        f"period: {report.period.label() if report.period else 'none'}",
        f"zones: {report.zone_count}",
        f"records: {report.record_count}",
        f"destination: {report.destination}",
        f"bronze_table: {report.bronze_table or 'none'}",
        f"output_file: {_display_path(report.output_file)}",
        f"outcome: {report.outcome}",
    ]
    if report.outcome == "failure":
        lines.append(f"failure: {report.failure}")
    return "\n".join(lines)


def _fetch_all_chunks(
    mode: str,
    period: Period,
    settings: Settings,
    zones: Sequence[BiddingZone],
    loaded_at: datetime,
    run_id: str,
    fetch: Fetch,
) -> list[dict[str, Any]]:
    chunks = split_chunks(period, settings.chunk_days)
    all_records: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for index, (chunk_start, chunk_end) in enumerate(chunks, start=1):
        logger.info(
            "fetching %s prices chunk %d/%d [%s, %s)",
            mode,
            index,
            len(chunks),
            chunk_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            chunk_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        response = fetch(chunk_start, chunk_end)
        chunk_records = validate_and_build_records(
            response, zones, chunk_start, chunk_end, mode, loaded_at, run_id
        )
        for record in chunk_records:
            key = (record["zone_code"], record["interval_start_utc"])
            if key in seen_keys:
                raise InvalidResponseError(
                    f"zone '{key[0]}': duplicate interval {key[1]} across chunks"
                )
            seen_keys.add(key)
        all_records.extend(chunk_records)
    return all_records


def _store_records(
    records: list[dict[str, Any]],
    report: RunReport,
    settings: Settings,
    loaded_at: datetime,
    insert: Insert,
) -> None:
    """Insert into bronze and/or write the run file, recording stored targets on `report`."""
    if settings.writes_warehouse:
        insert(build_bronze_rows(records))
        report.bronze_table = BRONZE_TABLE
        logger.info("inserted %d records into %s", len(records), BRONZE_TABLE)
    if settings.writes_file:
        file_name = output_file_name(report.mode, loaded_at, report.run_id)
        report.output_file = write_records(records, settings.output_dir, file_name)
        logger.info("wrote %d records to %s", len(records), report.output_file)


def _display_path(path: Path | None) -> str:
    if path is None:
        return "none"
    if path.is_relative_to(PROJECT_DIR):
        return str(path.relative_to(PROJECT_DIR))
    return str(path)
