"""Command line entry point: `python -m elering_grid actual|plan [--start-date … --end-date …]`.

Without dates, `actual` captures the last 48 hours and `plan` the window from 24 hours ago to 48
hours ahead. With dates, either mode backfills the inclusive range of UTC days.
"""

import argparse
import functools
import logging
import sys
import uuid
from datetime import UTC, datetime

from elering_grid.bronze import insert_rows
from elering_grid.client import fetch_json
from elering_grid.config import ConfigError, Settings
from elering_grid.job import RunReport, format_report, run_job
from elering_grid.windows import resolve_window

EXIT_SUCCESS = 0
EXIT_RUN_FAILED = 1
EXIT_REFUSED = 2


def main() -> int:
    args = _parse_args()
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    run_id = str(uuid.uuid4())
    now = datetime.now(UTC)

    try:
        settings = Settings.from_env()
        window = resolve_window(args.mode, now, args.start_date, args.end_date, settings)
    except ConfigError as exc:
        print(format_report(RunReport(run_id, args.mode, None, failure=f"reason={exc}")))
        return EXIT_REFUSED

    fetch = functools.partial(
        fetch_json,
        timeout=settings.timeout_seconds,
        max_attempts=settings.max_attempts,
        retry_base_seconds=settings.retry_base_seconds,
    )
    insert = functools.partial(
        insert_rows,
        url=settings.clickhouse_url,
        user=settings.clickhouse_user,
        password=settings.clickhouse_password,
        timeout=settings.timeout_seconds,
    )
    report = run_job(
        args.mode, window, settings, run_id=run_id, now=now, fetch=fetch, insert=insert
    )
    print(format_report(report))
    return EXIT_SUCCESS if report.outcome == "success" else EXIT_RUN_FAILED


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m elering_grid",
        description="Capture Estonian grid data from Elering into bronze.",
    )
    parser.add_argument("mode", choices=("actual", "plan"), help="which feed to capture")
    parser.add_argument(
        "--start-date",
        metavar="YYYY-MM-DD",
        help="first UTC day of a backfill (inclusive); needs --end-date",
    )
    parser.add_argument(
        "--end-date",
        metavar="YYYY-MM-DD",
        help="last UTC day of a backfill (inclusive, not after today); needs --start-date",
    )
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(main())
