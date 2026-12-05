# Implementation Plan: Decouple Weather and Electricity Price Pipelines

**Branch**: `tweaks` (spec directory `specs/005-decouple-source-pipelines`) | **Date**: 2026-12-05 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/005-decouple-source-pipelines/spec.md`

## Summary

Decouple the Open-Meteo weather (`open_meteo_weather`) and Elering electricity price (`elering_prices`) pipelines so each Airflow DAG builds and tests only its own data source's models plus the shared time dimension (`gold.dim_interval`), and eliminate the cross-source silver dependency in `gold.dim_interval`:

- **Calendar-generated `gold.dim_interval`**: Configure `dim_interval_start_year: 2024` and `dim_interval_end_year: 2027` under `vars:` in `dbt/dbt_project.yml` and rewrite `dbt/models/gold/dim_interval.sql` to generate every contiguous 60-minute UTC interval across those full calendar years (35,064 rows by default, covering leap year 2024 and non-leap years 2025–2027) with zero `ref()` or `source()` dependencies, compile-time bounds validation (`1970 <= start_year <= end_year <= 2105`), and 100% preserved columns, types, and Europe/Tallinn calendar/DST semantics ([R1](research.md#r1-pure-calendar-generation--configurable-bounds-for-golddim_interval)).
- **Cross-table test isolation (`indirect_selection: cautious`)**: Set `flags: { indirect_selection: cautious }` in `dbt/dbt_project.yml` and pass `--indirect-selection cautious` explicitly on every scoped `dbt build` command so building `gold.dim_interval` inside one pipeline never triggers the other pipeline's `relationships` test (`fact_price → dim_interval` during weather runs, or `fact_weather → dim_interval` during price runs), while full project builds (`make dbt-build`) continue executing 100% of models and tests ([R2](research.md#r2-preventing-cross-table-relationships-test-leakage-via-indirect_selection-cautious)).
- **Source-scoped Airflow DAG builds & preserved concurrency**: Update `build_silver` and `build_gold` in `airflow/dags/open_meteo_weather.py` and `airflow/dags/elering_prices.py` to select only their own seeds, silver models, gold dimensions/facts/marts, and shared `dim_interval` ([R3](research.md#r3-scoped-model-selection-strategy-explicit-model-names-vs-tags-vs-selectorsyml)). Preserve all schedules, ingestion commands, retry policies, manual parameters, `check_bronze_freshness` tasks, and the 1-slot `dbt_build` Airflow pool that serialises concurrent builds safely ([R4](research.md#r4-shared-golddim_interval-ownership--multi-dag-concurrency-safety)).
- **CI verification & documentation**: Update `.github/workflows/ci.yml` to run weather's scoped silver and gold builds first on an empty silver/gold warehouse (proving zero dependency on price tables), followed by electricity prices' scoped silver and gold builds without resetting, then fixture assertions (updating the existing `gold.dim_interval` check in `dbt/ci/assert_fixture_results.sql` in-place to verify `2024`–`2027`, leap year 2024, and Europe/Tallinn DST transitions) and a full `dbt build` ([R5](research.md#r5-automated-ci-verification--fixture-assertions-fr-013-fr-014)). Update `infra/README.md`, `dbt/models/gold/gold.yml`, and DAG docstrings; leave repository root `README.md` untouched ([R6](research.md#r6-documentation-boundaries-fr-015--constitution-v110)).

## Technical Context

**Language/Version**: Python 3.12 (Airflow DAGs); ClickHouse SQL + Jinja (dbt models and fixture assertions); YAML (dbt configuration, GitHub Actions CI)

**Primary Dependencies**: Existing stack dependencies only — `dbt-clickhouse==1.9.8` (`dbt-core` 1.9), Apache Airflow 3.1.8, ClickHouse 25.8.33, ruff, pytest. Zero new packages added ([R1–R6](research.md)).

**Storage**: ClickHouse `bronze` (untouched), `silver` (`weather_locations`, `open_meteo_weather`, `bidding_zones`, `elering_prices`), and `gold` (`dim_location`, `dim_bidding_zone`, calendar-generated `dim_interval`, `fact_weather`, `fact_price`, `mart_past_weather`).

**Testing**: dbt generic and singular data tests (`unique`, `not_null`, `relationships`, `within_range`, `accepted_values`, `unique_combination_of_columns`, SCD-2 and interior-day singular tests); GitHub Actions CI `dbt` job running sequential decoupled scoped builds against ClickHouse + updated `dbt/ci/assert_fixture_results.sql` ([R5](research.md#r5-automated-ci-verification--fixture-assertions-fr-013-fr-014)); `make lint` (`ruff`) and `make test` (`pytest`); end-to-end manual scenarios in [quickstart.md](quickstart.md).

**Target Platform**: Local Docker/Podman Compose stack (`compose.yaml`, Linux/macOS/WSL2) and GitHub Actions (`ubuntu-latest`) for CI.

**Project Type**: Data pipeline (dbt transformation project + Airflow orchestration DAGs + CI verification).

**Performance Goals**: `gold.dim_interval` rebuild (35,064 rows, pure ClickHouse calendar range) completes in well under 1 second; scoped `build_silver` and `build_gold` execute strictly fewer models/tests per pipeline run than the previous cross-source builds (weather gold: 20 nodes vs 41+; price gold: 30 nodes vs 41+).

**Constraints**: Zero breaking changes to any existing table schema or Superset dataset (`gold.mart_past_weather`); zero cross-source test leakage (`indirect_selection: cautious`); zero retries on dbt build failures (`retries=0`); concurrent weather and price DAG runs must never collide on `gold.dim_interval` or `/opt/dbt/target` (`pool="dbt_build"`); no hard-coded calendar years in SQL; no feature-specific additions to root `README.md`.

**Scale/Scope**: 2 orchestrated source pipelines (`open_meteo_weather`, `elering_prices`), 10 dbt buildables (2 seeds, 2 silver models, 5 gold models, 1 mart), 75 dbt tests, 35,064 default hourly rows in `gold.dim_interval` (`2024`–`2027`). Touches 8 existing files across `dbt/`, `airflow/`, `infra/`, and `.github/`; adds 0 new runtime files or dependencies.

All Technical Context items are resolved in [research.md](research.md). No `NEEDS CLARIFICATION` remains.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Gate | Status |
|---|---|---|
| I. Clean, Readable Python | Small, clear edits to `airflow/dags/open_meteo_weather.py` and `airflow/dags/elering_prices.py` with descriptive constants/commands, accurate `doc_md`, ruff compliance, and no hard-coded calendar bounds in SQL (`dbt_project.yml` `vars:`). Only 2 DAGs exist, so no shared DAG abstraction is introduced (Rule of Three). | ✅ Pass |
| II. Simplicity First | Zero new dependencies, zero new DAGs, zero new top-level directories, zero `selectors.yml` DSL indirection. Uses native dbt `vars:`, `--select`, `--indirect-selection cautious`, `flags.indirect_selection`, and the existing 1-slot `dbt_build` pool. | ✅ Pass |
| III. Minimal Tests for Core Functionality | Warehouse keys, referential integrity, calendar bounds, leap years, and DST transitions are verified via dbt tests and CI ClickHouse fixture assertions rather than redundant Python unit tests for thin Airflow BashOperator glue. | ✅ Pass |
| IV. Update Tests, Do Not Accumulate Regression Tests | Existing `gold.dim_interval` check in `dbt/ci/assert_fixture_results.sql` and the CI `dbt` job build step in `.github/workflows/ci.yml` are updated in-place to reflect calendar generation and decoupled builds; zero separate regression test files added. | ✅ Pass |
| V. Layered, Documented Data Model | Strict `bronze` → `silver` → `gold` layering preserved; UTC storage with `Europe/Tallinn` local attributes only in `dim_interval` and `mart_past_weather`; all fact grains and FK tests intact; `infra/README.md` and `dbt/models/gold/gold.yml` updated. | ✅ Pass |
| Stack, Layout, Workflow & Root `README.md` | Uses existing tools and directories (`dbt/`, `airflow/`, `infra/`, `.github/`); repository root `README.md` is left completely untouched (no feature-specific details added). | ✅ Pass |

**Post-design re-check (after Phase 1)**: ✅ Pass. Every design artifact ([research.md](research.md), [data-model.md](data-model.md), [contracts/dim-interval-model.md](contracts/dim-interval-model.md), [contracts/pipeline-dags.md](contracts/pipeline-dags.md), [quickstart.md](quickstart.md)) adheres to all five constitutional principles and governance boundaries with zero violations.

## Project Structure

### Documentation (this feature)

```text
specs/005-decouple-source-pipelines/
├── spec.md                              # Feature specification (with clarifications)
├── plan.md                              # This file (/speckit-plan output)
├── research.md                          # Phase 0 design decisions (R1–R6)
├── data-model.md                        # Phase 1 decoupled lineage & entity specs
├── quickstart.md                        # Phase 1 end-to-end validation scenarios
├── contracts/
│   ├── dim-interval-model.md            # gold.dim_interval config, schema & test contract
│   └── pipeline-dags.md                 # Scoped Airflow DAG & CI execution contract
├── checklists/
│   └── requirements.md                  # Spec quality checklist
└── tasks.md                             # Phase 2 (/speckit-tasks; not created by /speckit-plan)
```

### Source Code (repository root)

```text
dbt/
├── dbt_project.yml                      # Updated: + flags.indirect_selection: cautious; + vars dim_interval_start_year/end_year (2024–2027)
├── models/
│   └── gold/
│       ├── dim_interval.sql             # Updated: pure calendar generation from vars, compile-time bounds check, 0 silver refs
│       └── gold.yml                     # Updated: dim_interval description reflecting standalone calendar bounds
└── ci/
    └── assert_fixture_results.sql       # Updated: existing dim_interval assertion updated to 2024–2027 (35,064 rows, leap year, DST)

airflow/
└── dags/
    ├── open_meteo_weather.py            # Updated: scoped build_silver & build_gold (--indirect-selection cautious) + docstrings/doc_md
    └── elering_prices.py                # Updated: scoped build_silver & build_gold (--indirect-selection cautious) + docstrings/doc_md

infra/
└── README.md                            # Updated: decoupled lineage diagram, calendar-generated dim_interval docs, pipeline build scopes

.github/
└── workflows/
    └── ci.yml                           # Updated: sequential scoped builds (weather silver/gold on empty silver/gold -> elering silver/gold -> freshness -> assertions -> full dbt build)
```

**Structure Decision**: Preserves the repository's existing tool-oriented layout (`dbt/`, `airflow/`, `infra/`, `.github/`). Zero new runtime files, directories, or dependencies are introduced; `ingestion/`, `superset/`, `compose.yaml`, `airflow/entrypoint.sh`, `Makefile`, and repository root `README.md` require no changes.

## Complexity Tracking

No constitution violations to justify.
