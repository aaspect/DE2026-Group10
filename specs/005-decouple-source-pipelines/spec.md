# Feature Specification: Decouple Weather and Electricity Price Pipelines

**Feature Branch**: `tweaks` (spec directory: `specs/005-decouple-source-pipelines`)

**Created**: 2026-12-05

**Status**: Draft

**Input**: User description: "Decouple the weather (`open_meteo_weather`) and electricity prices (`elering_prices`) pipelines so each Airflow DAG builds and tests only the dbt models affected by its own data source, and convert `gold.dim_interval` into a pure calendar-generated dimension with no dependency on silver tables."

## Clarifications

### Session 2026-12-05

- Q: How should `gold.dim_interval` be built and kept populated now that it no longer depends on any silver table? → A: Include `gold.dim_interval` in both pipelines' gold build steps so either pipeline can bootstrap a fresh warehouse standalone (with existing concurrency serialisation preventing collisions).
- Q: What calendar date span should `gold.dim_interval` generate by default? → A: Fixed configurable full UTC calendar years defaulting to `2024`–`2027` inclusive (35,064 hourly rows), focused closely on the current project timeframe.
- Q: How should automated verification prove that the weather and electricity price pipelines are truly decoupled? → A: Run weather's scoped silver and gold builds first on an empty silver/gold warehouse (proving weather does not require price tables to exist), then run electricity prices' scoped silver and gold builds on the same warehouse without resetting between them, followed by the fixture assertions.

## User Scenarios & Testing *(mandatory)*

Currently, the weather (`open_meteo_weather`) and electricity prices (`elering_prices`) pipelines
are coupled in two ways:

1. The shared time dimension (`gold.dim_interval`) derives its start and end years by reading both
   `silver.open_meteo_weather` and `silver.elering_prices`, creating a cross-source dependency.
2. Both orchestrated pipelines rebuild and test the entire silver and gold layers across both data
   sources, so a missing table or data quality failure in one source breaks the other source's
   runs and every run performs unnecessary work on unrelated tables.

This feature breaks that coupling by converting `gold.dim_interval` into a pure calendar-generated
dimension with no dependency on any silver or bronze table, and by scoping each pipeline's silver
and gold transformation and testing stages exclusively to the models and checks belonging to its
own data source (alongside the shared calendar dimension it relies on).

### User Story 1 - Pure calendar-generated `gold.dim_interval` with no silver dependencies (Priority: P1)

A data engineer or scheduled pipeline builds `gold.dim_interval` without needing any weather or
electricity price data in bronze or silver. The dimension generates every UTC hour across a
configured range of full calendar years purely from calendar rules, preserving its existing
60-minute UTC grain, key format, and Europe/Tallinn calendar attributes so all downstream facts,
marts, and dashboards continue working seamlessly.

**Why this priority**: Removing `gold.dim_interval`'s upstream dependency on
`silver.open_meteo_weather` and `silver.elering_prices` is the structural prerequisite that breaks
the cross-source dependency graph and makes independent per-source pipelines possible.

**Independent Test**: On an empty warehouse where neither `silver.open_meteo_weather` nor
`silver.elering_prices` exists, build and test `gold.dim_interval` on its own. Verify that the
build succeeds, generates every contiguous UTC hour from 1 January of the configured start year
through 31 December of the configured end year (including leap years and Europe/Tallinn DST
transitions), keeps all existing columns and attribute semantics intact, and passes all key
uniqueness and non-null checks.

**Acceptance Scenarios**:

1. **Given** a fresh warehouse where no bronze or silver tables have been populated or built,
   **When** `gold.dim_interval` is built and tested, **Then** the build succeeds and produces one
   row per UTC hour across the full configured calendar span (rather than failing or producing an
   empty table).
2. **Given** `gold.dim_interval` has already been built once, **When** it is rebuilt with the same
   calendar bounds configuration, **Then** every calendar row and attribute (excluding the build
   timestamp) is identical to the previous build.
3. **Given** existing weather (`gold.fact_weather`, `gold.mart_past_weather`) and electricity price
   (`gold.fact_price`) tables with data inside the configured calendar span, **When** they join to
   `gold.dim_interval` and run referential integrity checks, **Then** every row matches a
   `gold.dim_interval` row and all existing columns and local-time attributes behave identically.
4. **Given** the configured calendar span covers both leap years and Europe/Tallinn daylight-saving
   transitions, **When** `gold.dim_interval` is built, **Then** leap years contain 8,784 UTC hours
   (including 29 February), non-leap years contain 8,760 UTC hours, every UTC hour appears exactly
   once, autumn clock-change local dates contain local hour 3 twice, and spring clock-change local
   dates omit local hour 3.

---

### User Story 2 - Weather pipeline (`open_meteo_weather`) builds and tests only weather models (Priority: P1)

When the `open_meteo_weather` pipeline runs (on its 6-hour schedule or via manual trigger), after
weather ingestion succeeds, its silver stage builds and tests only weather reference data and
`silver.open_meteo_weather`, and its gold stage builds and tests only `gold.dim_location`,
`gold.dim_interval`, `gold.fact_weather`, and `gold.mart_past_weather`. No electricity price
reference data, silver table, gold dimension, gold fact, or electricity price quality check runs
during a weather pipeline execution.

**Why this priority**: The weather pipeline runs four times a day and feeds the live past-weather
dashboard; decoupling it ensures electricity price issues or uninitialized price tables can never
block weather updates and eliminates redundant price rebuilds.

**Independent Test**: On a fresh warehouse where no electricity price tables have been built (or
where electricity price tables contain intentionally failing data), trigger `open_meteo_weather`.
Verify that weather ingestion, silver build, gold build, and bronze freshness check all succeed;
weather tables and `gold.dim_interval` are built and tested; and zero electricity price models or
quality checks (including `gold.fact_price` referential integrity checks against
`gold.dim_interval`) are executed.

**Acceptance Scenarios**:

1. **Given** a freshly initialized warehouse where no electricity price silver or gold tables have
   ever been built, **When** `open_meteo_weather` runs end-to-end, **Then** ingestion, silver
   build, gold build, and bronze freshness check all succeed, and only weather models plus
   `gold.dim_interval` are built and tested.
2. **Given** electricity price data in the warehouse is in a failing or broken state, **When**
   `open_meteo_weather` runs, **Then** the weather pipeline still succeeds and updates
   `gold.mart_past_weather` without running any electricity price models or quality checks.
3. **Given** a data quality test fails on a weather silver or gold model, **When**
   `open_meteo_weather` runs, **Then** downstream weather models are skipped and retain their last
   good data, the failed build step is not retried, and existing electricity price tables remain
   untouched.
4. **Given** normal scheduled or manual execution (with or without the `archive` parameter),
   **When** `open_meteo_weather` runs, **Then** forecast ingestion, 00:00 UTC / manual archive
   ingestion, ingestion retries, and the non-blocking bronze freshness check behave identically to
   before.

---

### User Story 3 - Electricity prices pipeline (`elering_prices`) builds and tests only price models (Priority: P1)

When the `elering_prices` pipeline runs (on its daily Europe/Tallinn schedule or via manual
daily/backfill trigger), after price ingestion succeeds, its silver stage builds and tests only
bidding-zone reference data and `silver.elering_prices`, and its gold stage builds and tests only
`gold.dim_bidding_zone`, `gold.dim_interval`, and `gold.fact_price`. No weather reference data,
silver table, gold dimension, gold fact, weather mart, or weather quality check runs during a
prices pipeline execution.

**Why this priority**: The electricity prices pipeline runs daily after day-ahead publication and
on demand for multi-month or multi-year historical backfills; decoupling it ensures weather issues
or uninitialized weather tables never block price delivery or backfills.

**Independent Test**: On a fresh warehouse where no weather tables have been built (or where
weather tables contain intentionally failing data), trigger `elering_prices` in daily or backfill
mode. Verify that price ingestion, silver build, gold build, and bronze freshness check all
succeed; electricity price tables and `gold.dim_interval` are built and tested; and zero weather
models or quality checks (including `gold.fact_weather` referential integrity checks against
`gold.dim_interval`) are executed.

**Acceptance Scenarios**:

1. **Given** a freshly initialized warehouse where no weather silver, gold, or mart tables have
   ever been built, **When** `elering_prices` runs end-to-end, **Then** ingestion, silver build,
   gold build, and bronze freshness check all succeed, and only electricity price models plus
   `gold.dim_interval` are built and tested.
2. **Given** weather data in the warehouse is in a failing or broken state, **When**
   `elering_prices` runs, **Then** the prices pipeline still succeeds and updates `gold.fact_price`
   without running any weather models or quality checks.
3. **Given** a data quality test fails on a price silver or gold model, **When** `elering_prices`
   runs, **Then** downstream price models are skipped and retain their last good data, the failed
   build step is not retried, and existing weather tables and marts remain untouched.
4. **Given** normal scheduled daily execution or a manual backfill with `start_date` and
   `end_date`, **When** `elering_prices` runs, **Then** daily schedule timing (14:30
   Europe/Tallinn), hourly ingestion retries, backfill parameters, and the non-blocking bronze
   freshness check behave identically to before.

---

### User Story 4 - Safe concurrent execution and verified isolation (Priority: P2)

Both decoupled pipelines can run at overlapping times without colliding on the shared calendar
dimension (`gold.dim_interval`) or shared transformation build state, and automated verification
exercises the same source-scoped silver and gold builds sequentially on a clean warehouse before
running fixture assertions.

**Why this priority**: Scheduled weather runs (every 6 hours) and daily or manual price runs can
overlap in time; preserving concurrency safety and running the source-scoped builds in automated
verification prevents accidental regressions as additional data sources are added later.

**Independent Test**: Trigger `open_meteo_weather` and `elering_prices` at the same time and verify
both complete cleanly with valid data in all tables. Run automated transformation verification and
confirm that running weather's scoped silver and gold builds first on an empty silver/gold
warehouse, followed by electricity prices' scoped silver and gold builds, passes all data quality
checks and fixture assertions.

**Acceptance Scenarios**:

1. **Given** both `open_meteo_weather` and `elering_prices` are triggered at overlapping times,
   **When** their silver and gold transformation steps run, **Then** neither pipeline fails due to
   table-replacement collisions on `gold.dim_interval` or shared build-artifact conflicts, and all
   resulting tables are valid.
2. **Given** automated verification starts with fixture bronze data and empty silver/gold layers,
   **When** weather's scoped silver and gold builds run first (while electricity price silver and
   gold tables do not yet exist) followed by electricity prices' scoped silver and gold builds,
   **Then** every scoped build succeeds and all fixture assertions across both sources pass.

---

### Edge Cases

- **Both bronze tables empty**: `gold.dim_interval` still builds cleanly and holds all UTC hours of
  the configured calendar span (rather than producing an empty table). Running either pipeline when
  its own bronze table is empty produces empty source-specific silver and fact tables while still
  building its reference dimension and `gold.dim_interval` cleanly.
- **Cross-table referential integrity checks on `gold.dim_interval`**: Both `gold.fact_weather` and
  `gold.fact_price` validate that every `interval_key` exists in `gold.dim_interval`. When one
  pipeline builds and tests `gold.dim_interval`, referential integrity checks owned by the *other*
  pipeline's fact table MUST NOT run; otherwise a missing or invalid other-source fact table would
  falsely fail the current pipeline.
- **Historical backfill or future timestamp outside configured calendar bounds**: If ingested data
  contains an interval earlier than the configured start year or later than the configured end
  year, the fact table's referential integrity check against `gold.dim_interval` fails explicitly
  (preventing silent row loss in downstream joins), and updating the configured calendar bounds
  resolves it without modifying transformation logic.
- **Year-end boundary (late December)**: Multi-day weather forecasts and next-day (`D+1`)
  electricity prices published in late December span into January of the following calendar year.
  The default calendar end year (`2027`) covers the 2026→2027 rollover cleanly.
- **Leap years and DST clock changes**: Every UTC hour across the multi-year calendar span appears
  exactly once in `gold.dim_interval`; leap years have 8,784 rows (including 29 February), non-leap
  years have 8,760 rows, autumn fallback produces two rows for local hour 3 on that Tallinn date,
  and spring forward produces zero rows for local hour 3 on that Tallinn date.
- **Concurrent execution of both pipelines**: Overlapping runs never corrupt `gold.dim_interval` or
  collide on shared runtime build artifacts.

## Requirements *(mandatory)*

### Functional Requirements

**Pure calendar-generated `gold.dim_interval`**

- **FR-001**: `gold.dim_interval` MUST be generated solely from calendar bounds and MUST have zero
  upstream dependencies on any bronze or silver table (including `silver.open_meteo_weather` and
  `silver.elering_prices`).
- **FR-002**: `gold.dim_interval` MUST generate one contiguous row per 60-minute UTC interval from
  `00:00:00 UTC` on 1 January of a configurable start year through `23:00:00 UTC` on 31 December of
  a configurable end year, defaulting to `2024` through `2027` inclusive.
- **FR-003**: `gold.dim_interval` MUST populate the full configured calendar span even when all
  bronze and silver tables are empty, and repeated builds with identical calendar bounds MUST
  produce identical rows and attribute values (apart from the build timestamp `loaded_at`).
- **FR-004**: `gold.dim_interval` MUST preserve all existing columns (`interval_key`,
  `interval_start_utc`, `interval_start_local`, `local_date`, `local_hour`, `day_of_week`,
  `is_weekend`, `month`, `year`, `iso_week`, `season`, `is_dst`, `loaded_at`), 60-minute UTC grain,
  key encoding (`YYYYMMDDhhmm` UTC), and Europe/Tallinn local-time semantics (including leap years
  and DST transitions) with zero breaking changes for downstream facts, marts, or dashboards.
- **FR-005**: Data quality checks on `gold.dim_interval` MUST continue to enforce uniqueness and
  non-nullness of `interval_key` and `interval_start_utc`.

**Weather pipeline (`open_meteo_weather`) isolation**

- **FR-006**: The `open_meteo_weather` pipeline's silver build step MUST build and test only
  weather reference data (`silver.weather_locations`) and `silver.open_meteo_weather`, and MUST NOT
  build or test any electricity price reference data or silver models.
- **FR-007**: The `open_meteo_weather` pipeline's gold build step MUST build and test only
  `gold.dim_location`, `gold.dim_interval`, `gold.fact_weather`, and `gold.mart_past_weather`, and
  MUST NOT build or test any electricity price gold models or checks—including cross-table
  referential integrity checks owned by `gold.fact_price` that reference `gold.dim_interval`.

**Electricity prices pipeline (`elering_prices`) isolation**

- **FR-008**: The `elering_prices` pipeline's silver build step MUST build and test only
  bidding-zone reference data (`silver.bidding_zones`) and `silver.elering_prices`, and MUST NOT
  build or test any weather reference data or silver models.
- **FR-009**: The `elering_prices` pipeline's gold build step MUST build and test only
  `gold.dim_bidding_zone`, `gold.dim_interval`, and `gold.fact_price`, and MUST NOT build or test
  any weather gold or mart models or checks—including cross-table referential integrity checks
  owned by `gold.fact_weather` that reference `gold.dim_interval`.

**Operational behaviour and concurrency**

- **FR-010**: Both pipelines MUST preserve failure isolation: if a silver or gold data quality
  check fails during a run, models downstream of that failing check MUST be skipped and keep their
  last good data, failed transformation build steps MUST NOT be retried automatically, and tables
  belonging to the other data source MUST remain untouched.
- **FR-011**: Both pipelines MUST preserve all existing ingestion behaviour, schedules, retry
  policies, manual trigger parameters (`archive` for weather; `start_date` and `end_date` for
  electricity prices), and non-blocking bronze freshness checks.
- **FR-012**: Overlapping or concurrent runs of `open_meteo_weather` and `elering_prices` MUST
  execute safely without corrupting `gold.dim_interval` or colliding on shared transformation
  runtime state.
- **FR-013**: A full transformation build across the entire project MUST continue to build and test
  all reference data, silver models, gold dimensions, gold facts, and marts cleanly in dependency
  order.

**Verification and documentation**

- **FR-014**: Automated transformation verification MUST be updated to reflect the calendar-generated
  `gold.dim_interval` span (updating existing assertions rather than accumulating separate
  regression tests) and MUST run weather's scoped silver and gold builds first on an empty
  silver/gold warehouse (proving weather does not require price tables to exist), followed by
  electricity prices' scoped silver and gold builds on the same warehouse without resetting between
  them, before executing the fixture assertions.
- **FR-015**: The warehouse data dictionary (`infra/README.md`) and pipeline/model descriptions MUST
  be updated to document `gold.dim_interval` as a standalone calendar-generated dimension with no
  silver dependencies and to reflect each pipeline's decoupled build scope, without adding
  feature-specific details to the repository root `README.md`.

### Key Entities *(include if feature involves data)*

- **`gold.dim_interval` (calendar-generated time dimension)**: Standalone 60-minute UTC calendar
  dimension covering a configurable range of full UTC calendar years (default `2024`–`2027`) with
  Europe/Tallinn local calendar attributes. Has no upstream table dependencies and serves as the
  conformed time dimension referenced by both weather and electricity price facts and marts.
- **Weather lineage (`open_meteo_weather`)**: The source-owned set of warehouse datasets built and
  verified by the weather pipeline: `bronze.open_meteo_weather` → `silver.weather_locations`,
  `silver.open_meteo_weather` → `gold.dim_location`, `gold.fact_weather`, `gold.mart_past_weather`
  (alongside shared `gold.dim_interval`).
- **Electricity prices lineage (`elering_prices`)**: The source-owned set of warehouse datasets
  built and verified by the prices pipeline: `bronze.elering_prices` → `silver.bidding_zones`,
  `silver.elering_prices` → `gold.dim_bidding_zone`, `gold.fact_price` (alongside shared
  `gold.dim_interval`).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of models and data quality checks executed during an `open_meteo_weather`
  pipeline run belong exclusively to the weather lineage and `gold.dim_interval`; 0 electricity
  price models or checks execute.
- **SC-002**: 100% of models and data quality checks executed during an `elering_prices` pipeline
  run belong exclusively to the electricity prices lineage and `gold.dim_interval`; 0 weather
  models or checks execute.
- **SC-003**: Triggering either `open_meteo_weather` or `elering_prices` alone on a freshly
  initialized warehouse (where the other source's silver and gold tables have never been built)
  succeeds end-to-end on the first run with 0 manual setup steps.
- **SC-004**: Introducing a failing data quality condition in one source's tables has 0 impact on
  the other source's pipeline, which still completes with 100% passing checks and refreshed
  outputs.
- **SC-005**: `gold.dim_interval` builds cleanly with 0 upstream silver dependencies, contains
  every UTC hour across its configured calendar span (exactly 35,064 hourly rows for the default
  `2024`–`2027` span, covering 1 leap year and 3 non-leap years), and passes 100% of uniqueness,
  non-null, and downstream referential integrity checks for both weather and electricity prices.
- **SC-006**: Concurrent runs of `open_meteo_weather` and `elering_prices` complete with 0
  build-collision errors and leave all source tables and `gold.dim_interval` complete and
  consistent.

## Assumptions

- **Default calendar bounds**: Defaulting `gold.dim_interval` to full UTC calendar years `2024`
  through `2027` (inclusive, 35,064 hourly rows) focuses on the project's active timeframe,
  covering historical backfills prior to the October 2025 market interval transition, all existing
  fixture data (2025–2026), and the 2026→2027 rollover while keeping table size minimal. Making the
  start and end years configurable allows widening the range later without altering model logic.
- **Shared calendar dimension ownership across pipelines**: Both source pipelines include
  `gold.dim_interval` in their gold build step so either pipeline can run standalone from a freshly
  initialized warehouse with zero manual setup and without adding a third orchestrated pipeline
  (consistent with project simplicity principles). Existing build concurrency serialisation keeps
  shared builds safe when pipelines overlap.
- **Governance and documentation boundaries**: Implementation follows `.specify/memory/constitution.md`
  (including updating existing assertions rather than accumulating regression tests, maintaining
  the bronze → silver → gold layering, and keeping the repository root `README.md` free of
  feature-specific details while updating `infra/README.md`).

**Out of scope**

- Adding deferred `gold.dim_interval` attributes (`is_ee_holiday`, `tariff_period`,
  `quarter_of_hour`).
- Creating a separate third orchestrated pipeline dedicated solely to shared dimensions.
- Cross-source analytical marts combining weather and electricity prices (none exist yet; their
  orchestration strategy will be specified when such marts are introduced).
- Changes to ingestion jobs, bronze table schemas, schedules, retry policies, or Superset
  dashboards.
