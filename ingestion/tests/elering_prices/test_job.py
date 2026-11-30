import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from elering_prices.bronze import BronzeLoadError
from elering_prices.client import FetchError
from elering_prices.config import BiddingZone, Settings, load_bidding_zones
from elering_prices.job import Fetch, Insert, RunReport, format_report, run_job
from elering_prices.periods import resolve_backfill_period, resolve_daily_period

RUN_ID = "3f2c9a8e-5b1d-4c47-9e0a-2d6f8b7c1a90"
NOW = datetime(2026, 11, 22, 12, 30, 5, tzinfo=UTC)
CREDENTIALS = {"CLICKHOUSE_USER": "pipeline", "CLICKHOUSE_PASSWORD": "pipeline"}


def build_chunk_response(
    zones: list[BiddingZone], start_utc: datetime, end_utc: datetime
) -> dict[str, Any]:
    data: dict[str, list[dict[str, Any]]] = {}
    for zone in zones:
        items: list[dict[str, Any]] = []
        cursor = start_utc
        while cursor < end_utc:
            step = (
                zone.historical_mtu_minutes
                if cursor < zone.mtu_switch_utc
                else zone.current_mtu_minutes
            )
            items.append({"timestamp": int(cursor.timestamp()), "price": 50.25})
            cursor += timedelta(minutes=step)
        data[zone.code.lower()] = items
    return {"success": True, "data": data}


def refuse_insert(rows: list[dict[str, Any]]) -> None:
    raise AssertionError("this run must not insert into bronze")


def run_daily_job(
    output_dir: Path,
    fetch: Fetch | None = None,
    *,
    destination: str = "warehouse",
    insert: Insert = refuse_insert,
) -> RunReport:
    settings = Settings.from_env(
        CREDENTIALS | {"ELERING_OUTPUT_DIR": str(output_dir)}, destination=destination
    )
    zones = load_bidding_zones(settings.zones_file)
    period = resolve_daily_period(NOW)
    actual_fetch = fetch or (lambda start, end: build_chunk_response(zones, start, end))
    return run_job(
        "daily",
        period,
        settings,
        zones,
        run_id=RUN_ID,
        now=NOW,
        fetch=actual_fetch,
        insert=insert,
    )


def test_default_destination_inserts_all_daily_records_and_writes_no_file(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    inserts: list[list[dict[str, Any]]] = []

    report = run_daily_job(output_dir, insert=inserts.append)

    [rows] = inserts
    assert len(rows) == 384
    assert {row["run_id"] for row in rows} == {RUN_ID}
    assert {row["record"]["zone_code"] for row in rows} == {"ee", "fi", "lv", "lt"}
    assert not output_dir.exists()
    assert report.outcome == "success"
    assert report.record_count == 384
    assert report.bronze_table == "bronze.elering_prices"
    assert report.output_file is None


def test_file_destination_creates_folder_and_writes_one_jsonl_file(tmp_path: Path) -> None:
    output_dir = tmp_path / "a" / "b"

    report = run_daily_job(output_dir, destination="file")

    output_files = list(output_dir.iterdir())
    assert [file.name for file in output_files] == [
        f"elering_prices_daily_20261122T123005Z_{RUN_ID}.jsonl"
    ]
    lines = output_files[0].read_text(encoding="utf-8").splitlines()
    assert len(lines) == 384
    assert {json.loads(line)["run_id"] for line in lines} == {RUN_ID}
    assert report.outcome == "success"
    assert report.record_count == 384
    assert report.bronze_table is None
    assert report.output_file == output_files[0]


def test_both_destinations_insert_before_writing_the_file(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    events: list[str] = []

    def insert(rows: list[dict[str, Any]]) -> None:
        events.append(f"insert with {len(list(output_dir.iterdir()))} files written")

    report = run_daily_job(output_dir, destination="both", insert=insert)
    events.append(f"finished with {len(list(output_dir.iterdir()))} files written")

    assert events == ["insert with 0 files written", "finished with 1 files written"]
    assert report.outcome == "success"
    assert report.bronze_table == "bronze.elering_prices"
    assert report.output_file == next(output_dir.iterdir())


def test_failed_insert_leaves_no_file(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"

    def fail_insert(rows: list[dict[str, Any]]) -> None:
        raise BronzeLoadError("bronze insert failed: ClickHouse code 60 (UNKNOWN_TABLE)")

    report = run_daily_job(output_dir, destination="both", insert=fail_insert)

    assert list(output_dir.iterdir()) == []
    assert report.outcome == "failure"
    assert report.failure == "reason=bronze insert failed: ClickHouse code 60 (UNKNOWN_TABLE)"
    assert report.record_count == 0
    assert report.bronze_table is None
    assert report.output_file is None


def test_fetch_or_validation_failure_inserts_nothing_and_writes_no_file(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"

    def fail_fetch(start: datetime, end: datetime) -> Any:
        raise FetchError("HTTP 503 after 3 attempts")

    report = run_daily_job(output_dir, fetch=fail_fetch, destination="both")

    assert list(output_dir.iterdir()) == []
    assert report.outcome == "failure"
    assert report.failure == "reason=HTTP 503 after 3 attempts"
    assert report.bronze_table is None
    assert report.output_file is None


def test_format_report_matches_contract(tmp_path: Path) -> None:
    succeeded = run_daily_job(tmp_path / "output", insert=lambda rows: None)
    failed = run_daily_job(
        tmp_path / "output",
        fetch=lambda start, end: {"success": False, "data": {}},
    )

    assert format_report(succeeded).splitlines() == [
        f"run_id: {RUN_ID}",
        "mode: daily",
        "period: 2026-11-23 (Europe/Tallinn)",
        "zones: 4",
        "records: 384",
        "destination: warehouse",
        "bronze_table: bronze.elering_prices",
        "output_file: none",
        "outcome: success",
    ]
    assert format_report(failed).splitlines()[:9] == [
        f"run_id: {RUN_ID}",
        "mode: daily",
        "period: 2026-11-23 (Europe/Tallinn)",
        "zones: 4",
        "records: 0",
        "destination: warehouse",
        "bronze_table: none",
        "output_file: none",
        "outcome: failure",
    ]
    assert format_report(failed).splitlines()[9].startswith("failure: reason=")


def test_backfill_combines_multiple_chunks_into_one_atomic_insert(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    settings = Settings.from_env(
        CREDENTIALS | {"ELERING_OUTPUT_DIR": str(output_dir), "ELERING_CHUNK_DAYS": "2"},
        destination="warehouse",
    )
    zones = load_bidding_zones(settings.zones_file)
    period = resolve_backfill_period(NOW, "2025-09-29", "2025-10-02")
    fetched_windows: list[tuple[datetime, datetime]] = []
    inserts: list[list[dict[str, Any]]] = []

    def fetch_chunk(start: datetime, end: datetime) -> dict[str, Any]:
        fetched_windows.append((start, end))
        return build_chunk_response(zones, start, end)

    report = run_job(
        "backfill",
        period,
        settings,
        zones,
        run_id=RUN_ID,
        now=NOW,
        fetch=fetch_chunk,
        insert=inserts.append,
    )

    assert len(fetched_windows) == 2
    [rows] = inserts
    assert len(rows) == 984
    assert {row["run_id"] for row in rows} == {RUN_ID}
    assert {row["mode"] for row in rows} == {"backfill"}
    assert report.outcome == "success"
    assert report.record_count == 984


def test_backfill_failure_on_second_chunk_inserts_nothing_and_writes_no_file(
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "output"
    settings = Settings.from_env(
        CREDENTIALS | {"ELERING_OUTPUT_DIR": str(output_dir), "ELERING_CHUNK_DAYS": "2"},
        destination="both",
    )
    zones = load_bidding_zones(settings.zones_file)
    period = resolve_backfill_period(NOW, "2025-09-29", "2025-10-02")
    calls = 0

    def fail_on_second_chunk(start: datetime, end: datetime) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise FetchError("HTTP 503 after 3 attempts")
        return build_chunk_response(zones, start, end)

    report = run_job(
        "backfill",
        period,
        settings,
        zones,
        run_id=RUN_ID,
        now=NOW,
        fetch=fail_on_second_chunk,
        insert=refuse_insert,
    )

    assert calls == 2
    assert list(output_dir.iterdir()) == []
    assert report.outcome == "failure"
    assert report.failure == "reason=HTTP 503 after 3 attempts"
    assert report.record_count == 0
    assert report.bronze_table is None
    assert report.output_file is None


def test_backfill_rejects_cross_chunk_duplicate_intervals(tmp_path: Path, monkeypatch: Any) -> None:
    output_dir = tmp_path / "output"
    settings = Settings.from_env(
        CREDENTIALS | {"ELERING_OUTPUT_DIR": str(output_dir)},
        destination="both",
    )
    zones = load_bidding_zones(settings.zones_file)
    period = resolve_backfill_period(NOW, "2025-10-01", "2025-10-01")
    overlapping_chunk = (period.start_utc, period.end_utc)
    monkeypatch.setattr(
        "elering_prices.job.split_chunks",
        lambda _period, _days: [overlapping_chunk, overlapping_chunk],
    )

    report = run_job(
        "backfill",
        period,
        settings,
        zones,
        run_id=RUN_ID,
        now=NOW,
        fetch=lambda start, end: build_chunk_response(zones, start, end),
        insert=refuse_insert,
    )

    assert list(output_dir.iterdir()) == []
    assert report.outcome == "failure"
    assert "duplicate" in (report.failure or "")
    assert report.record_count == 0
    assert report.bronze_table is None
    assert report.output_file is None
