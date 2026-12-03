{#
    Planned and measured consumption and production from Elering's plan feed, typed and
    deduplicated: one row per interval start and series type (`plan` or `actual`), taken from the
    latest plan snapshot. Earlier snapshots stay in bronze, where `retrieved_at` tells them apart.

    Intervals for which the latest snapshot has neither value, such as the not yet published end
    of the plan window, are left out, as are rows without a usable key.
#}
{{ config(
    materialized='table',
    engine='MergeTree()',
    order_by='(series_type, interval_start_utc)'
) }}

with parsed as (
    select
        parseDateTimeBestEffortOrNull(CAST(record.interval_start_utc, 'Nullable(String)'), 'UTC')
            as interval_start_utc,
        CAST(record.series_type, 'Nullable(String)') as series_type,
        CAST(record.consumption_mw, 'Nullable(Float64)') as consumption_mw,
        CAST(record.production_mw, 'Nullable(Float64)') as production_mw,
        retrieved_at,
        run_id,
        loaded_at
    from {{ source('bronze', 'elering_system_plan') }}
),

latest as (
    select *
    from parsed
    where interval_start_utc is not null
      and series_type in ('plan', 'actual')
    -- The latest snapshot wins; load time and run id break ties, so a rebuild always picks the
    -- same row.
    order by retrieved_at desc, loaded_at desc, run_id desc
    limit 1 by interval_start_utc, series_type
),

-- Values outside 0 to 3000 MW become NULL, with the same bounds as the dbt tests (see
-- elering_system).
cleaned as (
    select
        interval_start_utc,
        series_type,
        if(consumption_mw between 0 and 3000, consumption_mw, NULL) as consumption_mw,
        if(production_mw between 0 and 3000, production_mw, NULL) as production_mw,
        retrieved_at,
        run_id,
        loaded_at
    from latest
)

select
    assumeNotNull(interval_start_utc) as interval_start_utc,
    toLowCardinality(assumeNotNull(series_type)) as series_type,
    consumption_mw,
    production_mw,
    retrieved_at,
    run_id,
    loaded_at
from cleaned
where coalesce(consumption_mw, production_mw) is not null
