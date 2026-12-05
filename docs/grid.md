# Grid Pipeline (Elering)

End-to-end ingestion and transformation of Estonian grid data: measured consumption, production
and balances, and the consumption and production plan. For local stack setup, see
[README.md](../README.md).

```text
Elering /api/system ───────────► ingest_actual ─► bronze.elering_system ──────► silver.elering_system ──────┐
Elering /api/system/with-plan ─► ingest_plan ───► bronze.elering_system_plan ─► silver.elering_system_plan ─┴─► gold.fact_grid
                                 (Airflow)                                      (Airflow: build_silver, build_gold, run by dbt)
```

## Components

- **Ingestion**: package [ingestion/elering_grid/](../ingestion/elering_grid/), run as
  `python -m elering_grid actual|plan [--start-date YYYY-MM-DD --end-date YYYY-MM-DD]`.
- **Warehouse**: `bronze.elering_system` and `bronze.elering_system_plan`, created by
  [infra/clickhouse/init/05_bronze_elering_grid.sql](../infra/clickhouse/init/05_bronze_elering_grid.sql).
- **Airflow**: DAG `elering_grid` (paused by default), scheduled every hour at minute 20 (UTC).
- **dbt**: `silver.elering_system`, `silver.elering_system_plan`, `gold.fact_grid`, shared
  calendar-generated `gold.dim_interval`, and their tests.

All tables are described in the [data dictionary](../infra/README.md).

## Running the End-to-End Flow

1. The bronze tables are created only on a fresh data volume. On a stack that already ran before
   this pipeline existed, either run `make reset` (deletes all local data) or create them in place:

   ```bash
   docker compose exec -T clickhouse clickhouse-client --user pipeline --password pipeline \
       --multiquery < infra/clickhouse/init/05_bronze_elering_grid.sql
   ```

2. Start the stack: `make up`.
3. Switch on `elering_grid` in Airflow (<http://localhost:8080>), or from a terminal:

   ```bash
   docker compose exec airflow airflow dags unpause elering_grid
   ```

   A scheduled run loads the last 48 hours of measured values and the plan from 24 hours ago to
   48 hours ahead.
4. Backfill a range by triggering a run with both date params (inclusive UTC days, `end_date`
   not after today). The example queries need at least 13 months:

   ```bash
   docker compose exec airflow airflow dags trigger elering_grid \
       --conf '{"start_date": "2025-10-01", "end_date": "2026-12-02"}'
   ```

### DAG Tasks

| Task | What it does |
|---|---|
| `ingest_actual` | Fetches the actual feed, validates it and inserts the run into `bronze.elering_system` with one statement. |
| `ingest_plan` | Fetches the plan feed and inserts one snapshot of the plan into `bronze.elering_system_plan`. |
| `build_silver` | `dbt build --select elering_system elering_system_plan --indirect-selection cautious`: both grid silver models and their tests. Runs in the `dbt_build` pool. |
| `build_gold` | `dbt build --select dim_interval fact_grid --indirect-selection cautious`: calendar-generated `dim_interval`, `fact_grid`, and their tests. Runs in the `dbt_build` pool. |
| `check_bronze_freshness` | Warns in its log when the newest grid load is older than 3 hours. Runs even when an ingest failed, and never fails because of stale data. |

A backfill is split into requests of at most 31 days, and all of them form one run and one
insert. If any request fails, or the combined response is not valid, nothing is stored.

## Idempotency

Bronze is append-only: running the same window again adds rows under a new `run_id`. Silver keeps
one row per interval (the latest load) and one row per interval and series for the plan (the
latest snapshot), and gold is rebuilt from silver. A re-run therefore grows bronze and leaves
silver and gold unchanged, unless Elering has published newer values in the meantime.

To see it:

```bash
docker compose exec clickhouse clickhouse-client --user pipeline --password pipeline --query "
SELECT 'bronze.elering_system' AS table, count() AS rows, uniqExact(run_id) AS runs FROM bronze.elering_system
UNION ALL SELECT 'silver.elering_system', count(), uniqExact(run_id) FROM silver.elering_system
UNION ALL SELECT 'gold.fact_grid', count(), 0 FROM gold.fact_grid"
```

## Data Quality

- **Before the insert**, the job checks that the provider reports success, that there is at
  least one interval, that every interval has a valid start time, that every expected field is
  present, and that the plan feed has both series. Missing values are stored as NULL and do not
  fail a run. Elering delivers some intervals twice with identical content (early October
  2025): one copy is stored. Two copies of an interval with different values fail the run.
- **In silver**, a value outside what the grid can physically show becomes NULL: consumption and
  production outside 0 to 3000 MW, balances outside -3000 to 3000 MW.
- **dbt tests** check the grain of both silver models and of `fact_grid`, keys, accepted series
  types, the relationship to `dim_interval`, and the same value ranges. Because silver enforces
  the ranges first, a faulty provider value cannot fail a build in this or another DAG.

## Environment Variables

All have defaults; inside the stack nothing needs to be set. Outside it, put them in
`ingestion/.env` (see [ingestion/.env.example](../ingestion/.env.example)).

| Variable | Default | What it does |
|---|---|---|
| `ELERING_GRID_ACTUAL_URL` | `https://dashboard.elering.ee/api/system` | Endpoint of the actual feed |
| `ELERING_GRID_PLAN_URL` | `https://dashboard.elering.ee/api/system/with-plan` | Endpoint of the plan feed |
| `ELERING_GRID_ACTUAL_LOOKBACK_HOURS` | `48` | How far back a scheduled `actual` run reaches |
| `ELERING_GRID_PLAN_LOOKBACK_HOURS` | `24` | How far back a scheduled `plan` run reaches |
| `ELERING_GRID_PLAN_LOOKAHEAD_HOURS` | `48` | How far ahead a scheduled `plan` run reaches |
| `ELERING_GRID_MAX_DAYS_PER_REQUEST` | `31` | Largest span of one provider request in a backfill |
| `ELERING_GRID_MAX_ATTEMPTS` | `3` | Attempts per request on temporary failures |
| `ELERING_GRID_RETRY_BASE_SECONDS` | `2` | First retry delay; doubles on each further attempt |
| `ELERING_GRID_TIMEOUT_SECONDS` | `120` | Timeout of each request and of the bronze insert |
| `CLICKHOUSE_URL` | `http://localhost:8123` | Warehouse HTTP endpoint (set to `http://clickhouse:8123` in the stack) |
| `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` | none, required | The `pipeline` account, never the reader account |

## Design Notes

- **Hourly facts.** Elering delivers quarter-hour values since 27 November 2025 and hourly
  values before, except solar production, which is quarter-hourly throughout. `fact_grid`
  averages them to the hour. The average power over an hour in MW equals its energy in MWh.
- **Source of the measured rows.** `actual` rows come from the actual feed, which has every
  measure. The plan feed's own measured series only has consumption and production and stays in
  silver.
- **Renewable share** is not delivered by Elering. It is derived in gold as
  `100 * renewable_production_mw / production_mw` of the hour.
- **Plan versions.** The feed carries no version, so the retrieval time identifies one. Gold
  uses the latest snapshot per interval; earlier snapshots stay in bronze.
- **Solar production** is published about a day late, so it is NULL for the most recent hours.
