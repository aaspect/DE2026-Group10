"""Grid pipeline for Elering: ingest actual and plan → build silver → build gold, plus freshness.

- **Ingest**: the job in `ingestion/elering_grid` fetches Estonian grid data and inserts each run's
  records into bronze. `ingest_actual` loads the measured values into `bronze.elering_system`,
  `ingest_plan` loads a snapshot of the plan into `bronze.elering_system_plan`.
- **Build silver**: dbt builds every silver model and runs their tests, among them
  `silver.elering_system` and `silver.elering_system_plan`. All of silver, as in the other DAGs,
  because `gold.dim_interval` reads every silver model, so each must exist whichever DAG runs
  first on a fresh stack.
- **Build gold**: dbt builds the dimensions and facts, among them `gold.fact_grid`, and runs
  their tests.
- **Check bronze freshness**: dbt warns when the newest load is older than 3 hours. It runs after
  the ingest tasks whatever their outcome, and nothing waits for it.

Schedule: every hour at minute 20 (UTC). The dbt tasks run in the `dbt_build` pool, so they queue
behind another DAG's build instead of colliding with it. A scheduled run re-fetches the last 48
hours of actual values and the plan from 24 hours ago to 48 hours ahead, so late values and plan
changes are picked up.

Backfill: trigger a manual run with the `start_date` and `end_date` params (inclusive UTC days) to
load that range from both feeds instead.

Re-running a window is safe: bronze only grows, silver keeps the latest load per interval, and
gold is rebuilt from silver.
"""

from datetime import UTC, datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param

# `env -u PYTHONPATH` keeps Airflow's own site-packages from leaking into the isolated venvs.
# The backfill range reaches the shell through the environment, never as part of the command
# text, so a param value cannot change the command. Each option is added only when its param is
# set; the job refuses a run that gives only one of the two dates.
INGEST = """
cd /opt/ingestion
exec env -u PYTHONPATH /opt/venvs/ingestion/bin/python -m elering_grid {mode} \\
    ${{BACKFILL_START_DATE:+--start-date "$BACKFILL_START_DATE"}} \\
    ${{BACKFILL_END_DATE:+--end-date "$BACKFILL_END_DATE"}}
""".strip()
BACKFILL_ENV = {
    "BACKFILL_START_DATE": "{{ params.start_date or '' }}",
    "BACKFILL_END_DATE": "{{ params.end_date or '' }}",
}

DBT = "env -u PYTHONPATH /opt/venvs/dbt/bin/dbt"
PROJECT = "--project-dir /opt/dbt"
GRID_SOURCES = "source:bronze.elering_system source:bronze.elering_system_plan"
# Its own target path, so the freshness check never writes into /opt/dbt/target during a build.
FRESHNESS_TARGET = "--target-path /tmp/dbt-freshness-elering-grid"
# The 1-slot pool created in airflow/entrypoint.sh: it serialises dbt builds across DAGs, so two
# pipelines never rebuild a shared table such as gold.dim_interval at the same time.
DBT_BUILD_POOL = "dbt_build"
NO_RETRIES_NOTE = (
    "No retries: a failed model or test is not a temporary problem, and a retry would only "
    "rebuild the same failing models."
)

with DAG(
    dag_id="elering_grid",
    description="Ingest Elering grid data (actual and plan) into bronze and build fact_grid.",
    doc_md=__doc__,
    schedule="20 * * * *",
    start_date=datetime(2026, 11, 1, tzinfo=UTC),
    catchup=False,
    is_paused_upon_creation=True,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=5)},
    params={
        "start_date": Param(
            None,
            type=["null", "string"],
            format="date",
            description="Backfill: first UTC day to load (YYYY-MM-DD). Needs end_date.",
        ),
        "end_date": Param(
            None,
            type=["null", "string"],
            format="date",
            description="Backfill: last UTC day to load, not after today. Needs start_date.",
        ),
    },
    tags=["elering", "grid"],
):
    ingest_actual = BashOperator(
        task_id="ingest_actual",
        bash_command=INGEST.format(mode="actual"),
        env=BACKFILL_ENV,
        append_env=True,
        doc_md=(
            "Fetches the actual feed for the last 48 hours, or for the backfill range, validates "
            "it and inserts the run into `bronze.elering_system` with one statement: all rows "
            "or none."
        ),
    )
    ingest_plan = BashOperator(
        task_id="ingest_plan",
        bash_command=INGEST.format(mode="plan"),
        env=BACKFILL_ENV,
        append_env=True,
        doc_md=(
            "Fetches the plan feed from 24 hours ago to 48 hours ahead, or for the backfill "
            "range, validates it and inserts the snapshot into `bronze.elering_system_plan` "
            "with one statement."
        ),
    )

    build_silver = BashOperator(
        task_id="build_silver",
        bash_command=f"{DBT} build {PROJECT} --select silver",
        pool=DBT_BUILD_POOL,
        retries=0,
        doc_md=(
            "Runs `dbt build --select silver`: every silver model, including "
            "`silver.elering_system` and `silver.elering_system_plan`, and their tests. "
            f"{NO_RETRIES_NOTE}"
        ),
    )
    build_gold = BashOperator(
        task_id="build_gold",
        bash_command=f"{DBT} build {PROJECT} --select gold",
        pool=DBT_BUILD_POOL,
        retries=0,
        doc_md=(
            "Runs `dbt build --select gold`: the dimensions and facts, including "
            "`dim_interval` and `fact_grid`, and their tests. A failing test skips the models "
            f"downstream of it, which keep their last good data. {NO_RETRIES_NOTE}"
        ),
    )
    check_bronze_freshness = BashOperator(
        task_id="check_bronze_freshness",
        bash_command=f"{DBT} source freshness {PROJECT} {FRESHNESS_TARGET} --select {GRID_SOURCES}",
        # Staleness matters most when ingestion is failing, so this runs after failed ingests too.
        trigger_rule="all_done",
        retries=0,
        doc_md=(
            "Runs `dbt source freshness` on the two grid bronze tables. A newest load older "
            "than 3 hours gives a `WARN` line in the log; the task still succeeds."
        ),
    )

    [ingest_actual, ingest_plan] >> build_silver >> build_gold
    [ingest_actual, ingest_plan] >> check_bronze_freshness
