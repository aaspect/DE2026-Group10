-- Raw Estonian grid data from Elering, as two append-only tables.
--
-- Created once, on a fresh data volume, after 01_databases.sql. Written only by the ingestion job
-- (ingestion/elering_grid/bronze.py), which never runs DDL. Init scripts do not run again on an
-- existing volume, so a change here needs a migration or `make reset`.
--
-- `record` is ClickHouse's native JSON type without type hints: it holds every key and value of
-- one record, read as `record.<key>`. Timestamps inside it stay strings, because the job inserts
-- with input_format_try_infer_datetimes=0; typing happens in silver.

-- The actual feed: one row per delivered 5-minute row per run; an interval the provider delivers
-- twice with identical content is stored once. Grid frequency is filled on every row; the other
-- values only on rows that start a quarter hour. Before 27 Nov 2025 they are filled only on rows
-- that start a full hour, except solar production, which stays quarter-hourly.
CREATE TABLE IF NOT EXISTS bronze.elering_system
(
    record    JSON,
    run_id    UUID,
    loaded_at DateTime('UTC')
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(loaded_at)
ORDER BY (loaded_at, run_id);

-- The plan feed: one row per interval per series (`plan` or `actual`) per run. The feed has no
-- plan version, so `retrieved_at`, the time the run fetched it, identifies the version.
CREATE TABLE IF NOT EXISTS bronze.elering_system_plan
(
    record       JSON,
    run_id       UUID,
    retrieved_at DateTime('UTC'),
    loaded_at    DateTime('UTC')
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(loaded_at)
ORDER BY (retrieved_at, loaded_at, run_id);
