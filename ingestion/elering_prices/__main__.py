"""Command line entry point: `python -m elering_prices [daily|backfill] [options]`.

A run is stored in the bronze table by default; `--destination file|both` writes a local JSONL
run file instead or as well.
"""

import argparse
import functools
import logging
import sys
import uuid
from datetime import UTC, datetime

from elering_prices.bronze import insert_rows
from elering_prices.client import fetch_prices
from elering_prices.config import DESTINATIONS, ConfigError, Settings, load_bidding_zones
from elering_prices.job import RunReport, format_report, run_job
from elering_prices.periods import resolve_period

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

    refusal = RunReport(
        run_id=run_id,
        mode=args.mode,
        period=None,
        zone_count=0,
        destination=args.destination or "none",
    )
    try:
        settings = Settings.from_env(destination=args.destination)
        refusal.destination = settings.destination
        zones = load_bidding_zones(settings.zones_file)
        refusal.zone_count = len(zones)
        period = resolve_period(args.mode, now, args.start_date, args.end_date)
    except ConfigError as exc:
        refusal.failure = f"reason={exc}"
        print(format_report(refusal))
        return EXIT_REFUSED

    fetch = functools.partial(
        fetch_prices,
        settings.prices_url,
        timeout=settings.timeout_seconds,
        max_attempts=settings.max_attempts,
        retry_base_seconds=settings.retry_base_seconds,
    )
    insert = functools.partial(
        insert_rows,
        url=settings.clickhouse_url,
        user=settings.clickhouse_user or "",
        password=settings.clickhouse_password or "",
        timeout=settings.timeout_seconds,
    )
    report = run_job(
        args.mode, period, settings, zones, run_id=run_id, now=now, fetch=fetch, insert=insert
    )
    print(format_report(report))
    return EXIT_SUCCESS if report.outcome == "success" else EXIT_RUN_FAILED


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m elering_prices",
        description="Capture Elering day-ahead electricity prices for configured bidding zones.",
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default="daily",
        choices=("daily", "backfill"),
        help="operating mode (default: daily)",
    )
    parser.add_argument(
        "--start-date",
        metavar="YYYY-MM-DD",
        help="first UTC day of a backfill (inclusive); needs --end-date",
    )
    parser.add_argument(
        "--end-date",
        metavar="YYYY-MM-DD",
        help="last UTC day of a backfill (inclusive, not after tomorrow Europe/Tallinn); "
        "needs --start-date",
    )
    parser.add_argument(
        "--destination",
        choices=DESTINATIONS,
        help="where to store the run; overrides ELERING_DESTINATION (default: warehouse)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(main())
