"""Electricity prices pipeline for Elering: ingest → build silver → build gold, plus freshness.

- **Ingest**: the job in `ingestion/elering_prices` fetches day-ahead electricity prices for EE,
  FI, LV, and LT and inserts each run's records into `bronze.elering_prices` atomically.
- **Build silver**: dbt builds only `silver.bidding_zones` and `silver.elering_prices` with
  cautious indirect selection, and runs their tests.
- **Build gold**: dbt builds only `gold.dim_bidding_zone`, `gold.dim_interval`, and
  `gold.fact_price` with cautious indirect selection, and runs their tests.
- **Check bronze freshness**: dbt warns when the newest load is older than 26 hours. It runs after
  `ingest_prices` whatever its outcome, and nothing waits for it.

Schedule: daily at 14:30 Europe/Tallinn time (DST-aware), after Nord Pool's day-ahead publication.
On a manual run, set `start_date` and `end_date` (YYYY-MM-DD, inclusive UTC) to run a backfill.
"""

from datetime import UTC, datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param
from airflow.timetables.trigger import CronTriggerTimetable

# `env -u PYTHONPATH` keeps Airflow's own site-packages from leaking into the isolated venvs.
INGEST_PRICES = """
set -euo pipefail
set --
if [ -n "$BACKFILL_START_DATE" ]; then
    set -- "$@" --start-date "$BACKFILL_START_DATE"
fi
if [ -n "$BACKFILL_END_DATE" ]; then
    set -- "$@" --end-date "$BACKFILL_END_DATE"
fi
cd /opt/ingestion
if [ "$#" -gt 0 ]; then
    exec env -u PYTHONPATH /opt/venvs/ingestion/bin/python -m elering_prices backfill "$@"
else
    exec env -u PYTHONPATH /opt/venvs/ingestion/bin/python -m elering_prices daily
fi
""".strip()

DBT = "env -u PYTHONPATH /opt/venvs/dbt/bin/dbt"
PROJECT = "--project-dir /opt/dbt"
INDIRECT_SELECTION = "--indirect-selection cautious"
NO_RETRIES_NOTE = (
    "No retries: a failed model or test is not a temporary problem, and a retry would only "
    "rebuild the same failing models."
)

with DAG(
    dag_id="elering_prices",
    description="Ingest Elering day-ahead electricity prices into bronze and build silver and gold "
    "star-schema models.",
    doc_md=__doc__,
    schedule=CronTriggerTimetable("30 14 * * *", timezone="Europe/Tallinn"),
    start_date=datetime(2026, 11, 1, tzinfo=UTC),
    catchup=False,
    is_paused_upon_creation=True,
    max_active_runs=1,
    params={
        "start_date": Param(
            None,
            type=["null", "string"],
            description="First UTC date (YYYY-MM-DD, inclusive) for a manual backfill; "
            "requires end_date.",
        ),
        "end_date": Param(
            None,
            type=["null", "string"],
            description="Last UTC date (YYYY-MM-DD, inclusive) for a manual backfill; "
            "requires start_date.",
        ),
    },
    tags=["elering", "prices"],
):
    ingest_prices = BashOperator(
        task_id="ingest_prices",
        bash_command=INGEST_PRICES,
        env={
            "BACKFILL_START_DATE": "{{ params.start_date or '' }}",
            "BACKFILL_END_DATE": "{{ params.end_date or '' }}",
        },
        append_env=True,
        retries=6,
        retry_delay=timedelta(hours=1),
        doc_md=(
            "Fetches next-day (`D+1` Europe/Tallinn) prices in daily mode, or the inclusive UTC "
            "range when `start_date` and `end_date` params are set, and inserts the run into "
            "`bronze.elering_prices` atomically. Retries hourly up to 6 times for delayed "
            "day-ahead publication."
        ),
    )

    build_silver = BashOperator(
        task_id="build_silver",
        bash_command=(
            f"{DBT} build {PROJECT} --select bidding_zones elering_prices {INDIRECT_SELECTION}"
        ),
        retries=0,
        pool="dbt_build",
        doc_md=(
            "Runs `dbt build --select bidding_zones elering_prices "
            "--indirect-selection cautious`: the bidding zones seed, `silver.elering_prices`, "
            f"and their tests. Serialised via the `dbt_build` pool. {NO_RETRIES_NOTE}"
        ),
    )

    build_gold = BashOperator(
        task_id="build_gold",
        bash_command=(
            f"{DBT} build {PROJECT} --select dim_bidding_zone dim_interval fact_price "
            f"{INDIRECT_SELECTION}"
        ),
        retries=0,
        pool="dbt_build",
        doc_md=(
            "Runs `dbt build --select dim_bidding_zone dim_interval fact_price "
            "--indirect-selection cautious`: `dim_bidding_zone`, calendar-generated "
            "`dim_interval`, `fact_price`, and their tests (excluding weather and grid models "
            "and tests). Serialised via the `dbt_build` pool. A failing test skips downstream "
            f"models, which keep their last good data. {NO_RETRIES_NOTE}"
        ),
    )

    check_bronze_freshness = BashOperator(
        task_id="check_bronze_freshness",
        bash_command=(
            f"{DBT} source freshness {PROJECT} --target-path /tmp/dbt-freshness-elering "
            "--select source:bronze.elering_prices"
        ),
        trigger_rule="all_done",
        retries=0,
        doc_md=(
            "Runs `dbt source freshness` on `bronze.elering_prices`. A newest load older than 26 "
            "hours gives a `WARN` line in the log; the task still succeeds."
        ),
    )

    ingest_prices >> build_silver >> build_gold
    ingest_prices >> check_bronze_freshness
