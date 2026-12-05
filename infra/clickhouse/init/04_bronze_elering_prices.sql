-- Raw Elering day-ahead electricity prices, one row per bidding zone per interval per run.
--
-- Created once, on a fresh data volume, after 01_databases.sql. Append-only, and written only by
-- the ingestion job (ingestion/elering_prices/bronze.py), which never runs DDL. Init scripts do
-- not run again on an existing volume, so a change here needs a migration or `make reset`.
--
-- `record` is ClickHouse's native JSON type without type hints: it holds every key and value of
-- one record, read as `record.<key>`. Timestamps inside it stay strings, because the job inserts
-- with input_format_try_infer_datetimes=0; typing happens in silver.
CREATE TABLE IF NOT EXISTS bronze.elering_prices
(
    record    JSON,
    run_id    UUID,
    mode      LowCardinality(String),
    loaded_at DateTime('UTC')
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(loaded_at)
ORDER BY (mode, loaded_at, run_id);
