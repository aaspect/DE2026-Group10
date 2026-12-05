{#
    Estonian grid values per hour. Grain: one row per 60-minute interval per series type
    (`actual` or `plan`).

    - `actual` rows come from the actual feed (silver.elering_system), which has every measure.
      The plan feed's own actual series only has consumption and production, and stays in silver.
    - `plan` rows come from the latest plan snapshot (silver.elering_system_plan) and only have
      consumption and production.

    Quarter-hour values are averaged to the hour, so every measure is the average power in MW over
    the hour; an hour with fewer than four delivered values of a measure is the average of those
    it has, which before 27 November 2025 is the single hourly value for all but solar production.
    `renewable_share_pct` is derived here, because Elering does not deliver it:
    100 * renewable production / production of the hour.

    Materialization follows fact_price (specs/004-elering-prices-pipeline, R9): a full rebuild
    from silver into a plain MergeTree sorted by the grain. Silver already holds one row per
    key, so the rebuild cannot create duplicates and queries need no `FINAL`.
#}
{{ config(
    materialized='table',
    engine='MergeTree()',
    order_by='(series_type, interval_start_utc)'
) }}

with actual as (
    select
        toStartOfHour(interval_start_utc) as hour_start,
        'actual' as series_type,
        avg(consumption_mw) as consumption_mw,
        avg(production_mw) as production_mw,
        avg(renewable_production_mw) as renewable_production_mw,
        avg(solar_production_mw) as solar_production_mw,
        avg(system_balance_mw) as system_balance_mw,
        avg(ac_balance_mw) as ac_balance_mw,
        max(loaded_at) as loaded_at
    from {{ ref('elering_system') }}
    group by hour_start
),

plan as (
    select
        toStartOfHour(interval_start_utc) as hour_start,
        'plan' as series_type,
        avg(consumption_mw) as consumption_mw,
        avg(production_mw) as production_mw,
        CAST(NULL, 'Nullable(Float64)') as renewable_production_mw,
        CAST(NULL, 'Nullable(Float64)') as solar_production_mw,
        CAST(NULL, 'Nullable(Float64)') as system_balance_mw,
        CAST(NULL, 'Nullable(Float64)') as ac_balance_mw,
        max(loaded_at) as loaded_at
    from {{ ref('elering_system_plan') }} as plan_feed
    -- Qualified, because a bare `series_type` would mean the constant selected above.
    where plan_feed.series_type = 'plan'
    group by hour_start
),

hourly as (
    select * from actual
    union all
    select * from plan
)

select
    toUInt64(formatDateTime(hour_start, '%Y%m%d%H%i', 'UTC')) as interval_key,
    hour_start as interval_start_utc,
    toLowCardinality(series_type) as series_type,
    consumption_mw,
    production_mw,
    renewable_production_mw,
    solar_production_mw,
    system_balance_mw,
    ac_balance_mw,
    -- NULL when the hour has no production, and when the inputs give a share outside 0-100.
    if(
        production_mw > 0 and renewable_production_mw <= production_mw,
        100 * renewable_production_mw / production_mw,
        NULL
    ) as renewable_share_pct,
    loaded_at
from hourly
