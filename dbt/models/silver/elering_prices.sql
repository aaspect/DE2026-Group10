{#
    Elering day-ahead electricity prices, typed, cleaned, and deduplicated at delivered market
    resolution (60-minute before 2025-09-30T22:00:00Z, 15-minute from 2025-09-30T22:00:00Z onward).

    Grain: one row per (zone_code, interval_start_utc), taken from the latest load (`loaded_at DESC,
    run_id DESC`). Negative prices down to -500 EUR/MWh and zero prices are preserved untouched.
    Malformed, unknown-zone, or out-of-bounds bronze rows stay untouched in bronze and are excluded
    here without failing the build.
#}
{{ config(
    materialized='table',
    engine='MergeTree()',
    order_by='(zone_code, interval_start_utc)'
) }}

with parsed as (
    select
        upper(trim(accurateCastOrNull(record.zone_code, 'String'))) as zone_code,
        parseDateTimeBestEffortOrNull(
            accurateCastOrNull(record.interval_start_utc, 'String'), 'UTC'
        ) as interval_start_utc,
        accurateCastOrNull(record.price_eur_mwh, 'Float64') as price_eur_mwh,
        run_id,
        loaded_at
    from {{ source('bronze', 'elering_prices') }}
),

cleaned as (
    select
        zone_code,
        interval_start_utc,
        price_eur_mwh,
        run_id,
        loaded_at
    from parsed
    where zone_code in (select distinct zone_code from {{ ref('bidding_zones') }})
      and interval_start_utc is not null
      and price_eur_mwh is not null
      and isFinite(assumeNotNull(price_eur_mwh))
      and price_eur_mwh >= -500
      and price_eur_mwh <= 5000
)

select
    toLowCardinality(assumeNotNull(zone_code)) as zone_code,
    assumeNotNull(interval_start_utc) as interval_start_utc,
    assumeNotNull(price_eur_mwh) as price_eur_mwh,
    run_id,
    loaded_at
from cleaned
-- The latest load wins; the run id breaks a tie between two loads in the same second, so a
-- rebuild always picks the same row.
order by loaded_at desc, run_id desc
limit 1 by zone_code, interval_start_utc
