# Electricity Prices Pipeline (Elering)

End-to-end ingestion and transformation of Nord Pool day-ahead electricity prices, as published by
Elering, for the bidding zones `EE`, `FI`, `LV` and `LT`. For local stack setup, see
[README.md](../README.md).

```text
Elering /api/nps/price ─► ingest_prices ─► bronze.elering_prices ─► silver.elering_prices ─┐
bidding_zones seed ──────────────────────────────────────────────► silver.bidding_zones ──┼─► gold.dim_bidding_zone
                          (Airflow)                                                        └─► gold.fact_price
                                                       (Airflow: build_silver, build_gold, run by dbt)
```

## Components

- **Ingestion**: package [ingestion/elering_prices/](../ingestion/elering_prices/), run as
  `python -m elering_prices daily` or
  `python -m elering_prices backfill --start-date YYYY-MM-DD --end-date YYYY-MM-DD`.
- **Warehouse**: `bronze.elering_prices`, created by
  [infra/clickhouse/init/04_bronze_elering_prices.sql](../infra/clickhouse/init/04_bronze_elering_prices.sql).
- **Airflow**: DAG `elering_prices` (paused by default), scheduled daily at 14:30 Europe/Tallinn
  (DST-aware), after the day-ahead prices are published.
- **dbt**: the `bidding_zones` seed, `silver.elering_prices`, `gold.dim_bidding_zone` (SCD type 2),
  `gold.fact_price`, the shared calendar-generated `gold.dim_interval`, and their tests.

All tables are described in the [data dictionary](../infra/README.md).

## Running the End-to-End Flow

1. The bronze table is created only on a fresh data volume. On a stack that ran before this
   pipeline existed, either run `make reset` (deletes all local data) or create it in place:

   ```bash
   docker compose exec -T clickhouse clickhouse-client --user pipeline --password pipeline \
       --multiquery < infra/clickhouse/init/04_bronze_elering_prices.sql
   ```

2. Start the stack: `make up`.
3. Switch on `elering_prices` in Airflow (<http://localhost:8080>), or from a terminal:

   ```bash
   docker compose exec airflow airflow dags unpause elering_prices
   ```

   A scheduled run loads the next delivery day (tomorrow in Europe/Tallinn). Before the prices
   are published the run fails and retries every hour, up to 6 times.
4. Backfill a range by triggering a run with both date params (inclusive UTC days, `end_date` not
   after tomorrow). The example queries need at least 13 months:

   ```bash
   docker compose exec airflow airflow dags trigger elering_prices \
       --conf '{"start_date": "2025-11-01", "end_date": "2026-12-04"}'
   ```

### DAG Tasks

| Task | What it does |
|---|---|
| `ingest_prices` | Runs `daily` mode, or `backfill` when both date params are set. Validates the response and inserts the run into `bronze.elering_prices` with one statement. Retries hourly, up to 6 times. |
| `build_silver` | `dbt build --select bidding_zones elering_prices`: the bidding zones seed, `silver.elering_prices`, and their tests. Runs in the `dbt_build` pool. |
| `build_gold` | `dbt build --select dim_bidding_zone dim_interval fact_price`: `dim_bidding_zone`, calendar-generated `dim_interval`, `fact_price`, and their tests. Runs in the `dbt_build` pool. |
| `check_bronze_freshness` | Warns in its log when the newest price load is older than 26 hours. Runs even when the ingest failed, and never fails because of stale data. |

A backfill is split into requests of at most `ELERING_CHUNK_DAYS` days (default 31). All of them
form one run and one insert. If any request fails, or a response is not valid, nothing is stored.

### Running the Job Outside Airflow

From `ingestion/` with `uv run`, or inside the `airflow` container with
`/opt/venvs/ingestion/bin/python`:

```bash
# Daily mode: tomorrow's prices (Europe/Tallinn) into bronze.elering_prices
cd ingestion && uv run python -m elering_prices daily

# Backfill an inclusive range of UTC days
cd ingestion && uv run python -m elering_prices backfill --start-date 2025-09-29 --end-date 2025-10-02

# Write a local JSON Lines file instead, without ClickHouse credentials (warehouse | file | both)
cd ingestion && uv run python -m elering_prices backfill --start-date 2025-09-29 --end-date 2025-10-02 --destination file
```

## Idempotency

Bronze is append-only: loading the same days again adds rows under a new `run_id`. Silver keeps
one row per zone and interval (the latest load), and gold is rebuilt from silver. A re-run
therefore grows bronze and leaves silver and gold unchanged, unless Elering has published
corrected prices in the meantime.

To see it:

```bash
docker compose exec clickhouse clickhouse-client --user pipeline --password pipeline --query "
SELECT 'bronze.elering_prices' AS table, count() AS rows, uniqExact(run_id) AS runs FROM bronze.elering_prices
UNION ALL SELECT 'silver.elering_prices', count(), uniqExact(run_id) FROM silver.elering_prices
UNION ALL SELECT 'gold.fact_price', count(), 0 FROM gold.fact_price"
```

## Data Quality

- **Before the insert**, the job checks that the provider reports success and that every
  configured zone has a non-empty price list. It also checks that each zone has exactly the
  number of intervals the requested days should have, which allows for daylight-saving days and
  the switch to 15-minute prices. Every item needs a valid timestamp inside the requested window
  and a numeric price, and no interval may appear twice. Any failure stores nothing.
- **In silver**, rows with an unknown zone, a missing timestamp or a price outside -500 to
  5000 €/MWh are left out. They stay in bronze. Negative and zero prices are valid and kept.
- **dbt tests** check the grain of `silver.elering_prices` and `fact_price`, keys, accepted zone
  codes, the relationships to `dim_interval` and `dim_bidding_zone`, and the price range.
  Three custom tests check that the SCD2 versions of a zone don't overlap, that each zone has
  exactly one current version, and that every complete UTC day in `fact_price` has 24 hours per
  zone.

## Environment Variables

All have defaults; inside the stack nothing needs to be set. Outside it, put them in
`ingestion/.env` (see [ingestion/.env.example](../ingestion/.env.example)).

| Variable | Default | What it does |
|---|---|---|
| `ELERING_PRICES_URL` | `https://dashboard.elering.ee/api/nps/price` | Endpoint of the price feed |
| `ELERING_CHUNK_DAYS` | `31` | Largest span of one provider request in a backfill |
| `ELERING_MAX_ATTEMPTS` | `3` | Attempts per request on temporary failures |
| `ELERING_RETRY_BASE_SECONDS` | `2` | First retry delay; doubles on each further attempt |
| `ELERING_TIMEOUT_SECONDS` | `30` | Timeout of each request and of the bronze insert |
| `ELERING_OUTPUT_DIR` | `output/elering_prices` | Folder for run files (`file` or `both` destination) |
| `ELERING_ZONES_FILE` | `elering_prices/bidding_zones.toml` | Configured bidding zones |
| `ELERING_DESTINATION` | `warehouse` | `warehouse`, `file` or `both` |
| `CLICKHOUSE_URL` | `http://localhost:8123` | Warehouse HTTP endpoint (set to `http://clickhouse:8123` in the stack) |
| `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` | none | The `pipeline` account. Required when the destination includes `warehouse`. |

## Design Notes

- **Hourly facts.** Prices were hourly until 30 September 2025 22:00 UTC and are quarter-hourly
  since. Silver keeps the delivered resolution, and `fact_price` averages quarter-hours to the
  hour, so its grain is one row per zone per 60-minute interval.
- **SCD type 2 bidding zones.** `dim_bidding_zone` has two versions per zone: 60-minute market
  time units before the switch and 15-minute units after it. `fact_price` joins each hour to the
  version that was valid at that hour. The versions come from
  [ingestion/elering_prices/bidding_zones.toml](../ingestion/elering_prices/bidding_zones.toml)
  through the `bidding_zones` seed. A test fails if the two files differ.
- **Plain MergeTree, full rebuild.** Silver already holds one row per key, so gold is rebuilt as a
  plain `MergeTree` and queries need no `FINAL`.
- **Delivery days.** A delivery day is a Europe/Tallinn calendar day, so its prices span two UTC
  dates. Daily mode works in Tallinn time, backfills in UTC days.
