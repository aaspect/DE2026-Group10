# Research: Decouple Weather and Electricity Price Pipelines

**Feature**: `005-decouple-source-pipelines` | **Date**: 2026-12-05

All technical decisions for this feature are resolved below. Zero `NEEDS CLARIFICATION` items remain.

---

## R1: Pure Calendar Generation & Configurable Bounds for `gold.dim_interval`

- **Decision**: Define `dim_interval_start_year: 2024` and `dim_interval_end_year: 2027` under `vars:` in `dbt/dbt_project.yml`. Generate hourly UTC timestamps in `dbt/models/gold/dim_interval.sql` directly from these two integer years (`toDateTime('{{ start_year }}-01-01 00:00:00', 'UTC')` through exclusive upper bound `toDateTime('{{ end_year + 1 }}-01-01 00:00:00', 'UTC')`) with Jinja compile-time bounds validation (`1970 <= start_year <= end_year <= 2105`) and zero `ref()` or `source()` calls.
- **Rationale**:
  - Removes the only cross-source model dependency in the dbt graph (`dim_interval` previously unioned `ref('open_meteo_weather')` and `ref('elering_prices')`).
  - `dbt_project.yml` `vars:` satisfies Constitution Principle I (dates come from configuration files, never hard-coded inside SQL logic) and allows ad-hoc widening via `dbt build --vars '{"dim_interval_start_year": 2023, "dim_interval_end_year": 2030}'` without editing SQL.
  - Default `2024`–`2027` inclusive generates exactly `35,064` UTC hours (`8,784` for leap year 2024 + `3 × 8,760` for 2025, 2026, 2027), covering historical Elering backfills prior to the October 2025 MTU switch, all CI fixtures (2025–2026), and the 2026→2027 year-end rollover while keeping the table compact and sub-second to rebuild.
  - ClickHouse `DateTime('UTC')` (32-bit Unix epoch seconds) supports `1970-01-01 00:00:00` through `2106-02-07 06:28:15` UTC. Validating `1970 <= start_year <= end_year <= 2105` in Jinja via `exceptions.raise_compiler_error` catches reversed bounds, non-numeric strings (which Jinja `| int` coerces to `0`), and `DateTime` overflow at parse/compile time before touching ClickHouse.
  - Preserves all 13 columns, ClickHouse data types, `MergeTree()`, `order_by='interval_start_utc'`, `YYYYMMDDhhmm` UTC `interval_key`, and `Europe/Tallinn` calendar/DST formulas identically, so downstream facts, marts, and Superset dashboards experience zero breaking changes.
- **Alternatives considered**:
  - *Environment variables (`env_var('DIM_INTERVAL_START_YEAR', '2024')`) in `compose.yaml` and `.env.example`*: Adds configuration surface across Docker Compose and `.env.example` for a setting that changes rarely; `dbt_project.yml` `vars:` already lives in version-controlled config and supports CLI `--vars` override cleanly without new container env vars.
  - *Keep dynamic silver-derived bounds with a `try`/fallback*: Still couples `dim_interval` to silver tables in the dbt DAG, which directly violates FR-001 and breaks standalone source execution on an empty warehouse.
  - *Use `DateTime64` instead of `DateTime('UTC')`*: Unnecessary schema change; existing facts and marts use `DateTime('UTC')` and `2024`–`2027` (and up to `2105`) fits natively in `DateTime('UTC')`.

---

## R2: Preventing Cross-Table `relationships` Test Leakage via `indirect_selection: cautious`

- **Decision**: Configure `flags: { indirect_selection: cautious }` in `dbt/dbt_project.yml` AND pass `--indirect-selection cautious` explicitly on every source-scoped `dbt build` command in Airflow DAGs and CI.
- **Rationale**:
  - Both `gold.fact_weather` and `gold.fact_price` declare a `relationships` test on `interval_key` pointing to `ref('dim_interval')`. In dbt's DAG, each `relationships` test has two parents: its owning fact model and `dim_interval`.
  - Under dbt's default `indirect_selection: eager`, selecting `dim_interval` in weather's `build_gold` (`--select dim_location dim_interval fact_weather mart_past_weather`) automatically includes `relationships_fact_price_interval_key__interval_key__ref_dim_interval_` because one of its parents (`dim_interval`) is selected. On a fresh warehouse where `gold.fact_price` does not exist, that causes weather's `build_gold` to fail with `UNKNOWN_TABLE`; when `gold.fact_price` contains failing data, it breaks the weather pipeline (violating FR-007, FR-009, SC-001, SC-002, SC-003, SC-004).
  - Under `indirect_selection: cautious`, dbt includes a test if and only if **every** parent node referenced by that test is in the explicit `--select` set:
    - Weather `build_gold` (`dim_location dim_interval fact_weather mart_past_weather`): runs `relationships(fact_weather -> dim_interval)` and `relationships(fact_weather -> dim_location)`, and excludes `relationships(fact_price -> dim_interval)` and all other price tests.
    - Elering `build_gold` (`dim_bidding_zone dim_interval fact_price`): runs `relationships(fact_price -> dim_interval)`, `relationships(fact_price -> dim_bidding_zone)`, `fact_price_complete_interior_days`, and both `dim_bidding_zone` SCD-2 singular tests, and excludes `relationships(fact_weather -> dim_interval)` and all other weather tests.
    - Standalone `dbt build --select dim_interval` (User Story 1 Independent Test): runs only `dim_interval`'s 4 key tests (`unique`/`not_null` on `interval_key` and `interval_start_utc`) and succeeds on a completely empty warehouse.
    - Full `dbt build` (`make dbt-build`, FR-013): selects every seed, model, and mart, so 100% of all 75 project tests still execute identically to `eager`.
  - Setting both the project flag in `dbt_project.yml` (supported in `dbt-core` 1.8+/1.9) and the explicit CLI flag `--indirect-selection cautious` protects ad-hoc developer runs (`dbt build --select dim_interval`) while keeping Airflow/CI invocations self-documenting and resilient to any future dbt version changes.
- **Alternatives considered**:
  - *`indirect_selection: buildable`*: Also excludes sibling `relationships` tests (`fact_price -> dim_interval` when building weather, and vice versa), because neither fact is an ancestor of `dim_interval`. However, `cautious` is strictly easier to reason about (a test runs iff all its parents are explicitly selected) and guarantees no unselected table is ever queried during a scoped build.
  - *`--exclude fact_price` / `--exclude fact_weather` with `eager`*: Relying on greedy exclusion works today for two sources, but breaks silently the moment a third data source (e.g. `elering_system`) adds a fact table referencing `dim_interval`—every existing DAG's `--exclude` list would have to be edited. `cautious` scales automatically to any number of future sources.
  - *Removing `relationships` tests to `dim_interval`*: Unacceptable; violates FR-005, FR-007, FR-009, and Constitution Principle V (referential integrity must be enforced by dbt tests).

---

## R3: Scoped Model Selection Strategy (Explicit Model Names vs Tags vs `selectors.yml`)

- **Decision**: Use explicit seed and model names in `--select` on each Airflow task and CI step:
  - Weather silver: `--select weather_locations open_meteo_weather --indirect-selection cautious`
  - Weather gold: `--select dim_location dim_interval fact_weather mart_past_weather --indirect-selection cautious`
  - Elering silver: `--select bidding_zones elering_prices --indirect-selection cautious`
  - Elering gold: `--select dim_bidding_zone dim_interval fact_price --indirect-selection cautious`
- **Rationale**:
  - Simplest, most readable option (Constitution Principles I & II): each DAG file and CI step directly names the 2–4 resources it builds, matching the existing task `doc_md` descriptions and requiring zero new YAML files or tag plumbing across 6+ schema files.
  - Avoids introducing dbt `selectors.yml` DSL indirection for just two pipelines (Rule of Three: only two sources exist today).
  - Exact node membership is transparent and verifiable at a glance without tracing tag intersections (`tag:weather,path:models/gold` + `dim_interval`).
- **Alternatives considered**:
  - *`dbt/selectors.yml` named selectors (`--selector weather_silver`, etc.)*: Centralizes selection definitions in one file and bundles `indirect_selection: cautious`, which reduces duplication between Airflow DAGs and CI. Rejected for now under Constitution Principle II (Simplicity First / Rule of Three) because only 2 sources exist and explicit 2–4 model lists are far clearer to read directly in DAGs and CI. Can be reconsidered cleanly if a 3rd/4th source pipeline is added later.
  - *dbt `tags:` (`tag:weather`, `tag:elering`, `tag:shared`)*: Requires adding tags across `weather_locations.yml`, `bidding_zones.yml`, `silver.yml`, `gold.yml`, and `marts.yml`, plus layer-intersection syntax (`tag:weather,silver` vs `tag:weather,gold dim_interval`), adding indirection with no reduction in command length.

---

## R4: Shared `gold.dim_interval` Ownership & Multi-DAG Concurrency Safety

- **Decision**: Include `dim_interval` in both `open_meteo_weather.build_gold` and `elering_prices.build_gold`, and keep the existing 1-slot Airflow pool `dbt_build` (provisioned idempotently by `airflow/entrypoint.sh`) on `build_silver` and `build_gold` in both DAGs, along with isolated `--target-path /tmp/dbt-freshness-*` on `check_bronze_freshness`.
- **Rationale**:
  - Including `dim_interval` in both gold builds lets either DAG bootstrap a fresh warehouse standalone with zero manual steps and without introducing a third DAG (per Clarification Session 2026-12-05 and Constitution Principle II).
  - Rebuilding `dim_interval` (35,064 rows, pure ClickHouse in-memory range expression) takes ~0.1–0.2 seconds and is completely deterministic and idempotent.
  - Because `pool="dbt_build"` has 1 slot, Airflow's `LocalExecutor` guarantees at most one `dbt build` process runs at any instant across both DAGs—eliminating both ClickHouse table-replacement races on `gold.dim_interval` and concurrent write collisions on `/opt/dbt/target` (`manifest.json`, `run_results.json`, compiled SQL).
  - Ingestion tasks (`ingest_forecast`, `ingest_archive`, `ingest_prices`) and `check_bronze_freshness` tasks remain outside `dbt_build` so cross-source ingestion and freshness checks continue executing concurrently without blocking each other.
  - Any interleaving of `open_meteo_weather` and `elering_prices` build tasks produces identical, valid warehouse state because each source only mutates its own tables plus idempotent `gold.dim_interval`.
- **Alternatives considered**:
  - *Separate third Airflow DAG dedicated to `dim_interval`*: Rejected in spec clarifications and out of scope; adds operational overhead and requires manual/scheduled ordering before first run of either source pipeline.
  - *Removing `pool="dbt_build"` and adding per-DAG `--target-path`*: Would allow `build_gold` of both DAGs to run concurrently and collide on ClickHouse's atomic table replacement of `gold.dim_interval`. Keeping `pool="dbt_build"` prevents both table races and artifact races with zero new configuration.

---

## R5: Automated CI Verification & Fixture Assertions (FR-013, FR-014)

- **Decision**:
  1. Update `.github/workflows/ci.yml`'s `dbt` job to replace the single `dbt build` step with:
     - Weather scoped silver build (`weather_locations open_meteo_weather`) on empty silver/gold warehouse
     - Weather scoped gold build (`dim_location dim_interval fact_weather mart_past_weather`) while zero price silver/gold tables exist (directly proving weather isolation and zero `relationships(fact_price -> dim_interval)` leakage)
     - Elering scoped silver build (`bidding_zones elering_prices`) on the same warehouse without resetting
     - Elering scoped gold build (`dim_bidding_zone dim_interval fact_price`) on the same warehouse without resetting
     - `dbt source freshness --project-dir dbt`
     - `assert_fixture_results.sql` verifying the tables produced by the scoped builds
     - Full `dbt build --project-dir dbt` at the end to continuously verify FR-013 (`make dbt-build` full project build)
  2. Update the existing `gold.dim_interval` assertion in `dbt/ci/assert_fixture_results.sql` in-place (Constitution Principle IV) to verify:
     - `min(interval_start_utc) = '2024-01-01 00:00:00'` and `max(interval_start_utc) = '2027-12-31 23:00:00'`
     - `count() = 35064` (leap year 2024: `8784` UTC hours including 24 hours on `2024-02-29`; non-leap 2025–2027: `8760` UTC hours each)
     - Europe/Tallinn DST transitions: spring forward `2026-03-29` has 23 rows and 0 rows with `local_hour = 3`; autumn fallback `2026-10-25` has 25 rows and 2 rows with `local_hour = 3`.
- **Rationale**:
  - Directly satisfies FR-014 (Clarification Session 2026-12-05) without needing a second ClickHouse container or separate test script.
  - Because price tables literally do not exist in ClickHouse when weather's scoped builds run, any regression that re-introduces a silver price dependency in `dim_interval` or leaks a `fact_price` relationship test into weather's build fails CI immediately and deterministically.
  - Updating the existing `assert_fixture_results.sql` check obeys Constitution Principle IV ("Update Tests, Do Not Accumulate Regression Tests").
- **Alternatives considered**:
  - *Adding a separate CI job or separate SQL regression test file for decoupled builds*: Violates Constitution Principle IV and adds unnecessary CI runtime.
  - *Resetting silver/gold between weather and price scoped builds in CI*: Explicitly rejected in Clarification Session 2026-12-05; running sequentially without reset also verifies `dim_interval` idempotent rebuild and leaves both sources populated for the combined `assert_fixture_results.sql`.

---

## R6: Documentation Boundaries (FR-015 & Constitution v1.1.0)

- **Decision**: Update documentation in:
  - `infra/README.md`: Update the ASCII lineage diagram (show `gold.dim_interval` as a standalone calendar-generated dimension with no arrow from silver tables, referenced by `fact_weather`, `mart_past_weather`, and `fact_price`), update the `## gold.dim_interval` section (default `2024`–`2027`, configurable via `dbt/dbt_project.yml` `vars:`, zero silver dependencies), and note each pipeline's decoupled build scope.
  - `dbt/models/gold/gold.yml` and `dbt/models/gold/dim_interval.sql`: Update model description and header comment to describe pure calendar generation (`dim_interval_start_year`–`dim_interval_end_year`, default `2024`–`2027`) with no silver dependencies.
  - `airflow/dags/open_meteo_weather.py` and `airflow/dags/elering_prices.py`: Update module docstrings (`doc_md`) and `build_silver` / `build_gold` task `doc_md` to accurately reflect the exact scoped `dbt build` commands and model lists.
  - Repository root `README.md`: **Do not modify** (per Constitution v1.1.0 and FR-015).
- **Rationale**: Keeps all schema and pipeline documentation accurate in its constitutional home while keeping the root `README.md` strictly project-level.
