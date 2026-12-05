{#
    Measured Estonian grid values at the resolution Elering delivers them, typed and deduplicated:
    one row per interval start, taken from the latest load. The interval is a quarter hour.
    Before 27 November 2025 only solar production is delivered per quarter hour and the other
    values per hour, so the rows between full hours carry solar production alone there.

    The actual feed also delivers a row every 5 minutes on which only the grid frequency is
    filled. Those rows stay in bronze and are left out here, after deduplication, so a later load
    always replaces an earlier one. Rows without a usable interval start are left out as well.

    A value outside what the Estonian grid can physically show becomes NULL instead of failing a
    test, like the impossible weather values in open_meteo_weather: consumption and production
    outside 0 to 3000 MW, balances outside -3000 to 3000 MW. The dbt tests use the same bounds, so
    a faulty provider value can never fail a build, here or in another pipeline's DAG.
#}
{{ config(materialized='table', engine='MergeTree()', order_by='interval_start_utc') }}

with parsed as (
    select
        parseDateTimeBestEffortOrNull(CAST(record.interval_start_utc, 'Nullable(String)'), 'UTC')
            as interval_start_utc,
        CAST(record.consumption_mw, 'Nullable(Float64)') as consumption_mw,
        CAST(record.production_mw, 'Nullable(Float64)') as production_mw,
        CAST(record.renewable_production_mw, 'Nullable(Float64)') as renewable_production_mw,
        CAST(record.solar_production_mw, 'Nullable(Float64)') as solar_production_mw,
        CAST(record.losses_mw, 'Nullable(Float64)') as losses_mw,
        CAST(record.system_balance_mw, 'Nullable(Float64)') as system_balance_mw,
        CAST(record.ac_balance_mw, 'Nullable(Float64)') as ac_balance_mw,
        CAST(record.frequency_hz, 'Nullable(Float64)') as frequency_hz,
        run_id,
        loaded_at
    from {{ source('bronze', 'elering_system') }}
),

latest as (
    select *
    from parsed
    where interval_start_utc is not null
    -- The latest load wins; the run id breaks a tie between two loads in the same second, so a
    -- rebuild always picks the same row.
    order by loaded_at desc, run_id desc
    limit 1 by interval_start_utc
),

cleaned as (
    select
        interval_start_utc,
        if(consumption_mw between 0 and 3000, consumption_mw, NULL) as consumption_mw,
        if(production_mw between 0 and 3000, production_mw, NULL) as production_mw,
        if(renewable_production_mw between 0 and 3000, renewable_production_mw, NULL)
            as renewable_production_mw,
        if(solar_production_mw between 0 and 3000, solar_production_mw, NULL)
            as solar_production_mw,
        losses_mw,
        if(system_balance_mw between -3000 and 3000, system_balance_mw, NULL)
            as system_balance_mw,
        if(ac_balance_mw between -3000 and 3000, ac_balance_mw, NULL) as ac_balance_mw,
        frequency_hz,
        run_id,
        loaded_at
    from latest
)

select
    assumeNotNull(interval_start_utc) as interval_start_utc,
    consumption_mw,
    production_mw,
    renewable_production_mw,
    solar_production_mw,
    losses_mw,
    system_balance_mw,
    ac_balance_mw,
    frequency_hz,
    run_id,
    loaded_at
from cleaned
-- Frequency-only rows carry none of these values.
where coalesce(
    consumption_mw,
    production_mw,
    renewable_production_mw,
    solar_production_mw,
    losses_mw,
    system_balance_mw,
    ac_balance_mw
) is not null
