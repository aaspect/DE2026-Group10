{#
    Fails if any interior UTC date strictly between min(toDate(interval_start_utc)) and
    max(toDate(interval_start_utc)) does not have exactly 24 hourly rows per active bidding zone.

    Grouping by zone_code (via dim_bidding_zone) seamlessly sums pre- and post-switch versions on
    the 2025-09-30 MTU transition day. Passes with zero interior days when fact_price is empty or
    holds only a single daily D+1 run.

    Severity warn: a gap between a backfill range and the daily runs is normal, and as an error
    this test would fail build_gold in every DAG that builds gold.
#}
{{ config(severity='warn') }}

with bounds as (
    select
        min(toDate(interval_start_utc, 'UTC')) as min_date,
        max(toDate(interval_start_utc, 'UTC')) as max_date,
        count() as total_rows
    from {{ ref('fact_price') }}
),

interior_days as (
    select
        min_date + toIntervalDay(
            arrayJoin(range(1, toUInt64(greatest(dateDiff('day', min_date, max_date), 1))))
        ) as utc_date
    from bounds
    where total_rows > 0
      and dateDiff('day', min_date, max_date) >= 2
),

active_zones as (
    select distinct dim_zone.zone_code as zone_code
    from {{ ref('fact_price') }} as fact_price
    inner join {{ ref('dim_bidding_zone') }} as dim_zone
        on fact_price.zone_key = dim_zone.zone_key
),

expected_grid as (
    select
        active_zones.zone_code as zone_code,
        interior_days.utc_date as utc_date
    from active_zones
    cross join interior_days
),

actual_counts as (
    select
        dim_zone.zone_code as zone_code,
        toDate(fact_price.interval_start_utc, 'UTC') as utc_date,
        count() as hour_count
    from {{ ref('fact_price') }} as fact_price
    inner join {{ ref('dim_bidding_zone') }} as dim_zone
        on fact_price.zone_key = dim_zone.zone_key
    group by dim_zone.zone_code, toDate(fact_price.interval_start_utc, 'UTC')
)

select
    expected_grid.zone_code,
    expected_grid.utc_date,
    coalesce(actual_counts.hour_count, 0) as hour_count
from expected_grid
left join actual_counts
    on expected_grid.zone_code = actual_counts.zone_code
   and expected_grid.utc_date = actual_counts.utc_date
where coalesce(actual_counts.hour_count, 0) != 24
