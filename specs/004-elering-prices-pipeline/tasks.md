---

description: "Task list for the Elering Electricity Prices Pipeline implementation"
---

# Tasks: Elering Electricity Prices Pipeline

**Input**: Design documents from `/specs/004-elering-prices-pipeline/`

**Prerequisites**: `plan.md` (required), `spec.md` (required for user stories), `research.md`, `data-model.md`, `contracts/`, `quickstart.md`

**Tests**: Included. `spec.md` (FR-022, FR-026, FR-032, FR-033, SC-005, SC-007) and `research.md` (R12–R13) explicitly require offline pytest coverage of core ingestion logic and config-to-seed parity, dbt generic and singular tests, and CI fixture verification. Follow Constitution III & IV (focused tests per core behaviour, no regression-only tests).

**Organization**: Tasks are grouped by user story to enable independent implementation and testing of each story.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: Which user story this task belongs to (`US1`, `US2`, `US3`, `US4`)
- Paths are relative to the repository root
- Canonical field types, nullability, enum values, and validation bounds live in `specs/004-elering-prices-pipeline/data-model.md` and are cited explicitly as `data-model.md` (`Entity.field`) rather than duplicated here.

## Path Conventions

- **Ingestion package & tests**: `ingestion/elering_prices/`, `ingestion/tests/elering_prices/`
- **ClickHouse DDL & data dictionary**: `infra/clickhouse/init/`, `infra/README.md`
- **dbt project**: `dbt/seeds/silver/`, `dbt/models/silver/`, `dbt/models/gold/`, `dbt/tests/`, `dbt/ci/`
- **Orchestration**: `airflow/entrypoint.sh`, `airflow/dags/`
- **Stack & CI**: `Makefile`, `README.md`, `.github/workflows/ci.yml`

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Package wiring, environment template, and local output directory provisioning shared across ingestion and stack startup.

- [X] T001 Register `"elering_prices"` in `[tool.hatch.build.targets.wheel] packages` in `ingestion/pyproject.toml` and create empty package marker files `ingestion/elering_prices/__init__.py` and `ingestion/tests/elering_prices/__init__.py`
- [X] T002 [P] Document `ELERING_*` configuration defaults (`ELERING_PRICES_URL`, `ELERING_CHUNK_DAYS`, `ELERING_MAX_ATTEMPTS`, `ELERING_RETRY_BASE_SECONDS`, `ELERING_TIMEOUT_SECONDS`, `ELERING_OUTPUT_DIR`, `ELERING_ZONES_FILE`, `ELERING_DESTINATION`) per `contracts/ingestion-cli.md` in `ingestion/.env.example`
- [X] T003 [P] Update the `up` target in `Makefile` to pre-create `ingestion/output/elering_prices` alongside `ingestion/output/open_meteo`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Core bronze table DDL, bidding-zone source-of-truth configuration, and settings/zone loading that MUST be complete before ANY user story can be implemented or verified.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [X] T004 [P] Create ClickHouse bronze DDL script `infra/clickhouse/init/04_bronze_elering_prices.sql` defining `bronze.elering_prices` (`MergeTree`, `PARTITION BY toYYYYMM(loaded_at)`, `ORDER BY (mode, loaded_at, run_id)`) per `contracts/bronze-table.md` and `data-model.md` (`bronze.elering_prices.record`, `bronze.elering_prices.run_id`, `bronze.elering_prices.mode`, `bronze.elering_prices.loaded_at`)
- [X] T005 [P] Create bidding-zone reference configuration `ingestion/elering_prices/bidding_zones.toml` with the four default `[[zones]]` entries (`EE`, `FI`, `LV`, `LT`) per `data-model.md` (`bidding_zones.toml.code`, `bidding_zones.toml.name`, `bidding_zones.toml.historical_mtu_minutes`, `bidding_zones.toml.current_mtu_minutes`, `bidding_zones.toml.valid_from`, `bidding_zones.toml.mtu_switch_utc`)
- [X] T006 [P] Create offline unit tests in `ingestion/tests/elering_prices/test_config.py` covering `Settings.from_env` defaults, `ingestion/.env` precedence, destination validation, ClickHouse credential requirements, and `load_bidding_zones` validation refusals (empty list, duplicate codes, missing/invalid fields) per `contracts/ingestion-cli.md` and `data-model.md` (`bidding_zones.toml.code`, `bidding_zones.toml.name`, `bidding_zones.toml.historical_mtu_minutes`, `bidding_zones.toml.current_mtu_minutes`, `bidding_zones.toml.valid_from`, `bidding_zones.toml.mtu_switch_utc`)
- [X] T007 Implement `ConfigError`, `BiddingZone`, `Settings` (with `from_env`, `writes_warehouse`, `writes_file`, and `repr=False` on `clickhouse_password`), and `load_bidding_zones` in `ingestion/elering_prices/config.py` per `contracts/ingestion-cli.md` and `data-model.md` (`bidding_zones.toml.code`, `bidding_zones.toml.name`, `bidding_zones.toml.historical_mtu_minutes`, `bidding_zones.toml.current_mtu_minutes`, `bidding_zones.toml.valid_from`, `bidding_zones.toml.mtu_switch_utc`), loading `ingestion/.env` with `override=False` and resolving relative paths against `ingestion/` (makes T006 pass)

**Checkpoint**: Foundation ready — `bronze.elering_prices` DDL, `bidding_zones.toml`, and validated config loading exist; user story implementation can now begin.

---

## Phase 3: User Story 1 - Capture and load next-day electricity prices into bronze (Priority: P1) 🎯 MVP

**Goal**: Running `python -m elering_prices` (or `daily`) captures the next Europe/Tallinn calendar day (`D+1`, DST-aware) across all configured bidding zones, validates response completeness and integrity, and loads all records atomically into `bronze.elering_prices` (with `--destination warehouse|file|both` and structured stdout reporting).

**Independent Test**: With the stack running after day-ahead publication, run `python -m elering_prices daily` with default settings and verify `bronze.elering_prices` gains one row per configured zone per interval of `D+1` Europe/Tallinn (384 rows on a standard 15-min day) under one `run_id` with no local file written; repeat with `--destination file` and `--destination both` and verify an atomic `.jsonl` file is created without altering prior files, and verify incomplete responses or failed warehouse inserts leave zero rows in bronze and write no partial file.

### Tests for User Story 1 ⚠️

> **NOTE: Write these offline tests FIRST and ensure they FAIL before implementing T013–T019.**

- [X] T008 [P] [US1] Create offline unit tests in `ingestion/tests/elering_prices/test_periods.py` covering `resolve_daily_period` for `D+1` in `Europe/Tallinn` (standard 24h day, spring 23h DST day, autumn 25h DST day) and `expected_interval_count` across pre- and post-switch regimes per `research.md` (R2)
- [X] T009 [P] [US1] Create offline unit tests in `ingestion/tests/elering_prices/test_client.py` covering Elering HTTP GET query parameter formatting (`start`, inclusive `end - 1s`), exponential-backoff retries on 429/5xx/connection/timeout errors, and immediate `InvalidResponseError` on 4xx or non-JSON bodies per `contracts/elering-api.md`
- [X] T010 [P] [US1] Create offline unit tests in `ingestion/tests/elering_prices/test_records.py` covering response validation (`success`, missing/empty zones, bad or out-of-window timestamps, bool/NaN/non-numeric prices, duplicate timestamps, wrong slot counts) and raw record building (preserving negative/zero prices and lower-case provider zone codes) per `contracts/elering-api.md`
- [X] T011 [P] [US1] Create offline unit tests in `ingestion/tests/elering_prices/test_bronze.py` covering `build_bronze_rows`, single atomic `FORMAT JSONEachRow` HTTP POST URL/settings/headers/NDJSON payload, and `BronzeLoadError` formatting without credential leakage per `contracts/bronze-table.md`
- [X] T012 [P] [US1] Create offline unit tests in `ingestion/tests/elering_prices/test_job.py` covering daily run execution across destinations (`warehouse`, `file`, `both` warehouse-before-file ordering), zero rows/no file on fetch/validation/insert failure, and `format_report` stdout output per `contracts/ingestion-cli.md`

### Implementation for User Story 1

- [X] T013 [P] [US1] Implement `Period`, `resolve_daily_period` (`D+1` in `Europe/Tallinn` via stdlib `zoneinfo`), and `expected_interval_count` in `ingestion/elering_prices/periods.py` per `research.md` (R2) and `data-model.md` (`bidding_zones.toml.historical_mtu_minutes`, `bidding_zones.toml.current_mtu_minutes`, `bidding_zones.toml.mtu_switch_utc`) (makes T008 pass)
- [X] T014 [P] [US1] Implement `FetchError`, `InvalidResponseError`, and `fetch_prices` (stdlib `urllib.request`, `end - 1s` inclusive mapping, exponential backoff on transient failures, immediate failure on 4xx/non-JSON) in `ingestion/elering_prices/client.py` per `contracts/elering-api.md` (makes T009 pass)
- [X] T015 [P] [US1] Implement `BRONZE_TABLE`, `BronzeLoadError`, `build_bronze_rows`, and `insert_rows` (single atomic HTTP POST with `FORMAT JSONEachRow`, `date_time_input_format=best_effort`, `input_format_try_infer_datetimes=0`, `wait_end_of_query=1`, `input_format_parallel_parsing=0`, never logging credentials) in `ingestion/elering_prices/bronze.py` per `contracts/bronze-table.md` and `data-model.md` (`bronze.elering_prices.record`, `bronze.elering_prices.run_id`, `bronze.elering_prices.mode`, `bronze.elering_prices.loaded_at`) (makes T011 pass)
- [X] T016 [P] [US1] Implement `prepare_output_dir` and `write_records` (atomic temp file + `fsync` + `os.link` writing compact UTF-8 JSONL named `elering_prices_{mode}_{timestamp}_{run_id}.jsonl`) in `ingestion/elering_prices/output.py` per `contracts/ingestion-cli.md`
- [X] T017 [US1] Implement `validate_and_build_records` in `ingestion/elering_prices/records.py` per `contracts/elering-api.md` and `data-model.md` (`bronze.elering_prices.record.zone_code`, `bronze.elering_prices.record.interval_start_utc`, `bronze.elering_prices.record.price_eur_mwh`, `bronze.elering_prices.record.mode`, `bronze.elering_prices.record.run_id`, `bronze.elering_prices.record.loaded_at`), enforcing per-zone expected interval counts via `periods.py` (depends on T013; makes T010 pass)
- [X] T018 [US1] Implement `RunReport`, `run_job` (daily mode flow, warehouse-before-file destination ordering, atomic failure semantics), and `format_report` in `ingestion/elering_prices/job.py` per `contracts/ingestion-cli.md` (depends on T013–T017; makes T012 pass)
- [X] T019 [US1] Implement CLI entrypoint (`daily` default mode, `--destination`, exit codes `0`/`1`/`2`, stderr progress logging, stdout report) in `ingestion/elering_prices/__main__.py` per `contracts/ingestion-cli.md` (depends on T018)

**Checkpoint**: User Story 1 (MVP) is complete and independently testable offline (`make test`) and against ClickHouse (`python -m elering_prices daily`).

---

## Phase 4: User Story 2 - Backfill historical electricity prices across market resolutions (Priority: P1)

**Goal**: Running `python -m elering_prices backfill --start-date YYYY-MM-DD --end-date YYYY-MM-DD` validates the inclusive UTC date range before contacting Elering, splits long spans into `ELERING_CHUNK_DAYS` half-open chunks, preserves both pre-switch 60-minute and post-switch 15-minute intervals across `2025-09-30T22:00:00Z`, and loads the entire run atomically into bronze.

**Independent Test**: Run `python -m elering_prices backfill --start-date 2025-09-29 --end-date 2025-10-02` (in `file` and `warehouse` modes) and verify 984 records (4 zones × (46 pre-switch hourly + 200 post-switch 15-min slots)) land under one `run_id` with zero gaps across `2025-09-30T22:00:00Z`; verify invalid ranges (`start > end`, malformed date, `end > D+1`) exit `2` without contacting Elering; and verify a 1-year backfill completes in a single run.

### Tests for User Story 2 ⚠️

> **NOTE: Add these offline tests FIRST and ensure they FAIL before implementing T022–T024.**

- [X] T020 [P] [US2] Extend `ingestion/tests/elering_prices/test_periods.py` with offline unit tests for `resolve_backfill_period` (valid inclusive UTC range, refusal of missing/malformed dates, `start > end`, and `end > local_tomorrow`), `split_chunks` (`ELERING_CHUNK_DAYS` chunking including 1-year spans), and `expected_interval_count` across the `2025-09-30T22:00:00Z` MTU boundary
- [X] T021 [P] [US2] Extend `ingestion/tests/elering_prices/test_job.py` with offline unit tests for multi-chunk backfill runs combining all chunks into one atomic bronze insert, rejecting cross-chunk duplicate `(zone_code, interval_start_utc)` pairs, and writing zero rows/no file if any chunk fails

### Implementation for User Story 2

- [X] T022 [US2] Add `resolve_backfill_period` (inclusive UTC date parsing, `ConfigError` refusal on invalid bounds or `end_date > local_tomorrow`) and `split_chunks` (contiguous half-open chunks of `chunk_days`) to `ingestion/elering_prices/periods.py` per `contracts/ingestion-cli.md` and `contracts/elering-api.md` (makes T020 pass)
- [X] T023 [US2] Extend `run_job` in `ingestion/elering_prices/job.py` to fetch and validate multi-chunk backfill periods, reject duplicate `(zone_code, interval_start_utc)` pairs across chunks, and load all chunks in one atomic bronze insert and/or local JSONL file (depends on T022; makes T021 pass)
- [X] T024 [US2] Extend CLI argument parsing in `ingestion/elering_prices/__main__.py` to support `backfill` mode with `--start-date` and `--end-date`, refusing `--start-date`/`--end-date` in `daily` mode or invalid/missing backfill bounds with exit code `2` before contacting Elering (depends on T023)

**Checkpoint**: User Stories 1 and 2 both work independently; daily capture and historical backfills (including multi-month / 1-year spans crossing the October 2025 MTU transition) load atomically into bronze.

---

## Phase 5: User Story 3 - Build cleaned silver prices and gold star schema from bronze (Priority: P1)

**Goal**: `dbt build` builds `silver.bidding_zones`, `silver.elering_prices`, `gold.dim_bidding_zone` (SCD type 2), expanded `gold.dim_interval` (union of weather and price years), and `gold.fact_price` (60-minute grain averaging post-switch 15-minute intervals and joining historical `zone_key`), enforces all generic and singular dbt tests, and passes automated CI fixture checks.

**Independent Test**: Load `dbt/ci/bronze_elering_prices.jsonl` into `bronze.elering_prices` (including with `bronze.open_meteo_weather` empty), run `dbt build`, and verify: invalid/out-of-bounds bronze rows stay untouched in bronze and are excluded from silver without failing the build; negative/zero prices and deduplication winners (`loaded_at DESC, run_id DESC`) survive; `dim_bidding_zone` holds both SCD-2 versions per zone; `dim_interval` covers price years even without weather; `fact_price` produces 60-minute rows with exact 15-min arithmetic means linked to the right `zone_key`; all dbt tests and `assert_fixture_results.sql` pass; and rebuilding on unchanged bronze is idempotent.

### Tests & Reference Parity for User Story 3 ⚠️

> **NOTE: Write the seed parity pytest and singular dbt tests FIRST.**

- [X] T025 [P] [US3] Create offline parity pytest in `ingestion/tests/elering_prices/test_bidding_zones_seed.py` asserting that `dbt/seeds/silver/bidding_zones.csv` exactly matches the 8 SCD type 2 rows derived from `ingestion/elering_prices/bidding_zones.toml` (`zone_key` 1–8) per `research.md` (R7)
- [X] T026 [P] [US3] Create singular dbt test `dbt/tests/dim_bidding_zone_no_overlapping_windows.sql` verifying no two rows for the same zone have overlapping validity windows per `data-model.md` (`gold.dim_bidding_zone.zone_code`, `gold.dim_bidding_zone.valid_from`, `gold.dim_bidding_zone.valid_to`)
- [X] T027 [P] [US3] Create singular dbt test `dbt/tests/dim_bidding_zone_one_current_per_zone.sql` verifying every zone has exactly one current version per `data-model.md` (`gold.dim_bidding_zone.zone_code`, `gold.dim_bidding_zone.is_current`)
- [X] T028 [P] [US3] Create singular dbt test `dbt/tests/fact_price_complete_interior_days.sql` verifying every interior UTC date strictly between `min(toDate(interval_start_utc))` and `max(toDate(interval_start_utc))` has exactly 24 hourly rows per active `zone_code` (joined via `gold.dim_bidding_zone`, passing with zero interior days when empty or single-day) per `research.md` (R9) and `data-model.md` (`gold.fact_price.interval_start_utc`, `gold.fact_price.zone_key`)

### Implementation for User Story 3

- [X] T029 [P] [US3] Register `bronze.elering_prices` source (with `loaded_at_field: loaded_at`, `warn_after: {count: 26, period: hour}`, and metadata `not_null` tests) in `dbt/models/sources.yml` per `contracts/bronze-table.md` and `data-model.md` (`bronze.elering_prices.record`, `bronze.elering_prices.run_id`, `bronze.elering_prices.mode`, `bronze.elering_prices.loaded_at`)
- [X] T030 [P] [US3] Create `dbt/seeds/silver/bidding_zones.csv` (8 SCD type 2 rows), add its schema/tests in `dbt/seeds/silver/bidding_zones.yml`, and register `bidding_zones` `+column_types` in `dbt/dbt_project.yml` per `data-model.md` (`silver.bidding_zones.zone_key`, `silver.bidding_zones.zone_code`, `silver.bidding_zones.zone_name`, `silver.bidding_zones.mtu_minutes`, `silver.bidding_zones.valid_from`, `silver.bidding_zones.valid_to`, `silver.bidding_zones.is_current`) (makes T025 pass)
- [X] T031 [US3] Create `dbt/models/silver/elering_prices.sql` (`MergeTree()`, `ORDER BY (zone_code, interval_start_utc)`) parsing `bronze.elering_prices` safely via `accurateCastOrNull` and `parseDateTimeBestEffortOrNull`, filtering to valid `{{ ref('bidding_zones') }}` codes and finite plausible prices while keeping negative/zero values, and deduplicating via `ORDER BY loaded_at DESC, run_id DESC LIMIT 1 BY zone_code, interval_start_utc` per `data-model.md` (`silver.elering_prices.zone_code`, `silver.elering_prices.interval_start_utc`, `silver.elering_prices.price_eur_mwh`, `silver.elering_prices.run_id`, `silver.elering_prices.loaded_at`) (depends on T029, T030)
- [X] T032 [P] [US3] Add `elering_prices` documentation and dbt tests (`unique_combination_of_columns`, `not_null`, `accepted_values`, `within_range`) to `dbt/models/silver/silver.yml` per `data-model.md` (`silver.elering_prices.zone_code`, `silver.elering_prices.interval_start_utc`, `silver.elering_prices.price_eur_mwh`, `silver.elering_prices.run_id`, `silver.elering_prices.loaded_at`) (depends on T031)
- [X] T033 [P] [US3] Create `dbt/models/gold/dim_bidding_zone.sql` (`MergeTree()`, `ORDER BY (zone_code, valid_from)`) projecting `{{ ref('bidding_zones') }}` with UTC `DateTime` / `Nullable(DateTime)` validity bounds and `loaded_at` per `data-model.md` (`gold.dim_bidding_zone.zone_key`, `gold.dim_bidding_zone.zone_code`, `gold.dim_bidding_zone.zone_name`, `gold.dim_bidding_zone.mtu_minutes`, `gold.dim_bidding_zone.valid_from`, `gold.dim_bidding_zone.valid_to`, `gold.dim_bidding_zone.is_current`, `gold.dim_bidding_zone.loaded_at`) (depends on T030)
- [X] T034 [P] [US3] Update `dbt/models/gold/dim_interval.sql` so its `bounds` CTE unions `interval_start_utc` from both `{{ ref('open_meteo_weather') }}` and `{{ ref('elering_prices') }}` while preserving empty-silver behaviour and all existing columns per `data-model.md` (`gold.dim_interval.interval_key`, `gold.dim_interval.interval_start_utc`, `gold.dim_interval.interval_start_local`, `gold.dim_interval.local_date`, `gold.dim_interval.local_hour`, `gold.dim_interval.day_of_week`, `gold.dim_interval.is_weekend`, `gold.dim_interval.month`, `gold.dim_interval.year`, `gold.dim_interval.iso_week`, `gold.dim_interval.season`, `gold.dim_interval.is_dst`, `gold.dim_interval.loaded_at`) (depends on T031)
- [X] T035 [US3] Create `dbt/models/gold/fact_price.sql` (`MergeTree()`, `ORDER BY (zone_key, interval_start_utc)`) aggregating `{{ ref('elering_prices') }}` to 60-minute UTC hours (`avg(price_eur_mwh)`, `max(loaded_at)`), deriving `interval_key`, and joining `{{ ref('dim_bidding_zone') }}` on `[valid_from, valid_to)` per `data-model.md` (`gold.fact_price.interval_key`, `gold.fact_price.zone_key`, `gold.fact_price.interval_start_utc`, `gold.fact_price.price_eur_mwh`, `gold.fact_price.loaded_at`) (depends on T031, T033, T034)
- [X] T036 [US3] Add `dim_bidding_zone` and `fact_price` documentation and dbt tests (`unique`, `not_null`, `accepted_values`, `relationships`, `within_range`, `unique_combination_of_columns`) and update `dim_interval` description in `dbt/models/gold/gold.yml` per `data-model.md` (`gold.dim_bidding_zone.zone_key`, `gold.dim_bidding_zone.zone_code`, `gold.dim_bidding_zone.zone_name`, `gold.dim_bidding_zone.mtu_minutes`, `gold.dim_bidding_zone.valid_from`, `gold.dim_bidding_zone.valid_to`, `gold.dim_bidding_zone.is_current`, `gold.dim_bidding_zone.loaded_at`, `gold.fact_price.interval_key`, `gold.fact_price.zone_key`, `gold.fact_price.interval_start_utc`, `gold.fact_price.price_eur_mwh`, `gold.fact_price.loaded_at`) (depends on T033, T034, T035)
- [X] T037 [P] [US3] Create CI bronze fixture `dbt/ci/bronze_elering_prices.jsonl` covering pre-switch hourly rows, the full `2025-09-30` MTU-switch interior UTC day, post-switch 15-minute fractional averages, negative/zero prices, overlapping newer-`loaded_at` and same-second `run_id` tie-breaker loads, and excluded invalid/out-of-bounds bronze rows per `research.md` (R12)
- [X] T038 [P] [US3] Extend `dbt/ci/assert_fixture_results.sql` with `throwIf(...)` assertions verifying `silver.elering_prices`, `gold.dim_bidding_zone`, `gold.dim_interval` (2025 + 2026 union), and `gold.fact_price` hourly means and historical `zone_key` linkage per `research.md` (R12) (depends on T036, T037)
- [X] T039 [P] [US3] Update the `dbt` job in `.github/workflows/ci.yml` to apply `infra/clickhouse/init/04_bronze_elering_prices.sql` and load `dbt/ci/bronze_elering_prices.jsonl` (using `--date_time_input_format=best_effort --input_format_try_infer_datetimes=0`) before `dbt build` per `research.md` (R12) (depends on T004, T037)

**Checkpoint**: User Story 3 is complete — silver prices and the full gold star schema (`dim_bidding_zone`, expanded `dim_interval`, `fact_price`) build cleanly, pass all dbt tests (even when weather bronze is empty), and are verified by CI fixtures.

---

## Phase 6: User Story 4 - Orchestrate daily price ingestion and star-schema builds (Priority: P2)

**Goal**: Provide the scheduled `elering_prices` Airflow DAG (daily 14:30 `Europe/Tallinn`, 6 hourly retries on ingest, manual `start_date`/`end_date` backfill params, `build_silver` → `build_gold` with `retries=0`, non-blocking `check_bronze_freshness`) and serialise dbt builds across `open_meteo_weather` and `elering_prices` via a 1-slot `dbt_build` pool.

**Independent Test**: Start a fresh stack (`make reset && make up`), verify `dbt_build` pool has `slots = 1` and `elering_prices` is registered paused, unpause and trigger both `elering_prices` (daily default and manual backfill conf) and `open_meteo_weather` together, and verify all tasks succeed without build conflicts and survive `make down && make up`.

### Implementation for User Story 4

- [X] T040 [P] [US4] Update `airflow/entrypoint.sh` to run `airflow db migrate` and idempotently provision the 1-slot `dbt_build` pool (`airflow pools set dbt_build 1 ...`) before `exec airflow standalone` per `contracts/elering-dag.md`
- [X] T041 [P] [US4] Update `airflow/dags/open_meteo_weather.py` to assign `pool="dbt_build"` to `build_silver` and `build_gold` and pass `--target-path /tmp/dbt-freshness-open-meteo` to `check_bronze_freshness` per `contracts/elering-dag.md`
- [X] T042 [US4] Create `airflow/dags/elering_prices.py` implementing the `elering_prices` DAG (`CronTriggerTimetable("30 14 * * *", timezone="Europe/Tallinn")`, `is_paused_upon_creation=True`, `max_active_runs=1`, `catchup=False`, nullable `start_date`/`end_date` `Param`s passed via `env`/`append_env=True`, `ingest_prices` with `retries=6` and `retry_delay=timedelta(hours=1)`, `build_silver` and `build_gold` with `retries=0` and `pool="dbt_build"`, and `check_bronze_freshness` with `trigger_rule="all_done"` and `--target-path /tmp/dbt-freshness-elering`) per `contracts/elering-dag.md` (depends on T019, T024, T036, T040)

**Checkpoint**: All four user stories are implemented and orchestrated with cross-DAG dbt build serialisation.

---

## Phase 7: Polish & Cross-Cutting Concerns

**Purpose**: Documentation updates (FR-034, FR-035) and final offline + end-to-end validation.

- [X] T043 [P] Update `infra/README.md` data dictionary to document `bronze.elering_prices` (replacing the stale planned typed-column entry), `silver.bidding_zones`, `silver.elering_prices`, `gold.dim_bidding_zone`, expanded `gold.dim_interval`, and `gold.fact_price` per `data-model.md` (FR-034)
- [X] T044 [P] Update `README.md` to document running `ingestion/elering_prices` (`daily`, `backfill`, `--destination`), environment variables, and triggering/monitoring the `elering_prices` Airflow DAG (FR-035)
- [X] T045 Run `make lint && make test` and execute end-to-end validation steps §1–§6 in `specs/004-elering-prices-pipeline/quickstart.md` (fresh stack init, CLI file mode & refusal, MTU-switch backfill with empty weather bronze, 1-year backfill timing, idempotency, and concurrent `elering_prices` + `open_meteo_weather` DAG runs)

---

## Dependencies & Execution Order

### Phase Dependencies

```text
Phase 1: Setup (T001–T003)
   │
   ▼
Phase 2: Foundational (T004–T007)  ── BLOCKS ALL USER STORIES
   │
   ├──► Phase 3: US1 Daily Ingestion (T008–T019) 🎯 MVP
   │       │
   │       ▼
   │    Phase 4: US2 Historical Backfill (T020–T024)
   │       │
   ├──► Phase 5: US3 Silver & Gold Star Schema (T025–T039)
   │       │
   └───────┴──► Phase 6: US4 Airflow Orchestration (T040–T042)
                   │
                   ▼
                Phase 7: Polish & Validation (T043–T045)
```

### User Story Dependencies

- **User Story 1 (P1)**: Starts immediately after Phase 2 (Foundational). No dependencies on other user stories.
- **User Story 2 (P1)**: Extends the ingestion modules (`periods.py`, `job.py`, `__main__.py`) created in User Story 1, so it runs after US1.
- **User Story 3 (P1)**: Starts immediately after Phase 2 (Foundational) — can proceed in parallel with US1 and US2 because dbt models only require `bronze.elering_prices` DDL (T004), `bidding_zones.toml` (T005), and `config.py` (T007) for seed parity testing, and are independently verified via `dbt/ci/bronze_elering_prices.jsonl`.
- **User Story 4 (P2)**: Pool provisioning (T040) and weather DAG updates (T041) can start after Phase 2, while `elering_prices.py` (T042) integrates US1/US2 CLI commands and US3 dbt models.

### Within Each User Story

- Tests FIRST (write failing offline pytest / singular dbt tests before implementation).
- Leaf modules (`periods`, `client`, `bronze`, `output`; dbt `sources`, `seeds`) before orchestrators (`records`, `job`, `__main__`; `silver`, `gold` dims, `fact_price`).
- Models before schema/CI assertions (`silver.yml`, `gold.yml`, `assert_fixture_results.sql`).

### Parallel Opportunities

- **Phase 1**: `T002` and `T003` run in parallel with `T001`.
- **Phase 2**: `T004`, `T005`, and `T006` run in parallel before `T007`.
- **US1**: All five test files (`T008`–`T012`) run in parallel; four leaf modules (`T013`–`T016`) run in parallel before `T017` → `T018` → `T019`.
- **US2**: Both test extensions (`T020`, `T021`) run in parallel before `T022` → `T023` → `T024`.
- **US3**: All test files (`T025`–`T028`), source registration (`T029`), seed creation (`T030`), and CI fixture (`T037`) run in parallel; after `T031`, `T032`/`T033`/`T034` run in parallel before `T035` → `T036`, followed by `T038`/`T039` in parallel.
- **US4**: `T040` and `T041` run in parallel before `T042`.
- **Polish**: `T043` and `T044` run in parallel before `T045`.

---

## Parallel Example: User Story 1

```bash
# Launch all US1 offline unit test files together:
Task: "T008 [P] [US1] Create offline unit tests in ingestion/tests/elering_prices/test_periods.py"
Task: "T009 [P] [US1] Create offline unit tests in ingestion/tests/elering_prices/test_client.py"
Task: "T010 [P] [US1] Create offline unit tests in ingestion/tests/elering_prices/test_records.py"
Task: "T011 [P] [US1] Create offline unit tests in ingestion/tests/elering_prices/test_bronze.py"
Task: "T012 [P] [US1] Create offline unit tests in ingestion/tests/elering_prices/test_job.py"

# Launch all US1 leaf implementation modules together:
Task: "T013 [P] [US1] Implement Period, resolve_daily_period, and expected_interval_count in ingestion/elering_prices/periods.py"
Task: "T014 [P] [US1] Implement FetchError, InvalidResponseError, and fetch_prices in ingestion/elering_prices/client.py"
Task: "T015 [P] [US1] Implement BRONZE_TABLE, BronzeLoadError, build_bronze_rows, and insert_rows in ingestion/elering_prices/bronze.py"
Task: "T016 [P] [US1] Implement prepare_output_dir and write_records in ingestion/elering_prices/output.py"
```

## Parallel Example: User Story 3

```bash
# Launch US3 tests, source registration, seed, and CI fixture together:
Task: "T025 [P] [US3] Create offline parity pytest in ingestion/tests/elering_prices/test_bidding_zones_seed.py"
Task: "T026 [P] [US3] Create singular dbt test dbt/tests/dim_bidding_zone_no_overlapping_windows.sql"
Task: "T027 [P] [US3] Create singular dbt test dbt/tests/dim_bidding_zone_one_current_per_zone.sql"
Task: "T028 [P] [US3] Create singular dbt test dbt/tests/fact_price_complete_interior_days.sql"
Task: "T029 [P] [US3] Register bronze.elering_prices source in dbt/models/sources.yml"
Task: "T030 [P] [US3] Create dbt/seeds/silver/bidding_zones.csv, bidding_zones.yml, and register column_types in dbt/dbt_project.yml"
Task: "T037 [P] [US3] Create CI bronze fixture dbt/ci/bronze_elering_prices.jsonl"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Setup (`T001`–`T003`)
2. Complete Phase 2: Foundational (`T004`–`T007`) — blocks all stories
3. Complete Phase 3: User Story 1 (`T008`–`T019`)
4. **STOP and VALIDATE**: Run `make lint && make test` and verify daily `D+1` bronze ingestion (`warehouse`, `file`, `both`, and failure cases)

### Incremental Delivery

1. Setup + Foundational (`T001`–`T007`) → Bronze table DDL, zone config, and settings ready
2. Add User Story 1 (`T008`–`T019`) → Daily `D+1` capture into bronze verified (MVP)
3. Add User Story 2 (`T020`–`T024`) → Historical chunked backfill across October 2025 MTU switch verified
4. Add User Story 3 (`T025`–`T039`) → Silver cleaning/dedup, SCD-2 `dim_bidding_zone`, shared `dim_interval`, `fact_price`, and CI fixture checks verified
5. Add User Story 4 (`T040`–`T042`) → Scheduled `elering_prices` DAG and `dbt_build` pool concurrency serialisation verified
6. Polish (`T043`–`T045`) → `infra/README.md`, `README.md`, and full `quickstart.md` §1–§6 walkthrough verified

### Parallel Team Strategy

With two developers after Phase 2 completes:

- **Developer A**: User Story 1 (`T008`–`T019`) → User Story 2 (`T020`–`T024`)
- **Developer B**: User Story 3 (`T025`–`T039`) in parallel using `dbt/ci/bronze_elering_prices.jsonl`
- **Together**: User Story 4 (`T040`–`T042`) and Polish (`T043`–`T045`)

---

## Notes

- `[P]` tasks touch different files and have no dependency on incomplete tasks in the same wave.
- `[Story]` labels map every story task directly to `spec.md` user stories (`US1`–`US4`) for traceability.
- Never log or print `CLICKHOUSE_PASSWORD` in ingestion output, errors, or Airflow logs.
- Keep `ingestion/elering_prices/` self-contained using Python 3.12 stdlib + `python-dotenv` only (zero new dependencies, Constitution II).
- Commit after each completed phase or logical group and verify `make lint && make test` stays green.
