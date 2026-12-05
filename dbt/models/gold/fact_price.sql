{#
    Hourly day-ahead electricity prices by bidding zone.
    Grain: one row per bidding zone per 60-minute UTC interval.

    Pre-switch 60-minute silver intervals pass through unchanged; post-switch 15-minute silver
    intervals are aggregated to the arithmetic mean per UTC hour. Each hour joins the historically
    valid SCD type 2 row in dim_bidding_zone on [valid_from, valid_to).
#}
{{ config(
    materialized='table',
    engine='MergeTree()',
    order_by='(zone_key, interval_start_utc)'
) }}

with hourly as (
    select
        zone_code,
        toStartOfHour(interval_start_utc) as hour_start_utc,
        avg(price_eur_mwh) as price_eur_mwh,
        max(loaded_at) as loaded_at
    from {{ ref('elering_prices') }}
    group by zone_code, hour_start_utc
)

select
    toUInt64(formatDateTime(hourly.hour_start_utc, '%Y%m%d%H%i', 'UTC')) as interval_key,
    dim_zone.zone_key as zone_key,
    hourly.hour_start_utc as interval_start_utc,
    hourly.price_eur_mwh as price_eur_mwh,
    hourly.loaded_at as loaded_at
from hourly
inner join {{ ref('dim_bidding_zone') }} as dim_zone
    on hourly.zone_code = dim_zone.zone_code
where hourly.hour_start_utc >= dim_zone.valid_from
  and (dim_zone.valid_to is null or hourly.hour_start_utc < dim_zone.valid_to)
