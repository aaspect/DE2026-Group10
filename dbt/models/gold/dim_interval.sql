{#
    Standalone calendar-generated time dimension: one row per UTC hour with Europe/Tallinn
    calendar attributes, and zero upstream bronze or silver dependencies.

    Covers 1 January 00:00:00 UTC of `dim_interval_start_year` through 31 December 23:00:00 UTC of
    `dim_interval_end_year` (defaults: 2024–2027 in dbt_project.yml; override with `--vars`).

    Deferred attributes from the project plan: is_ee_holiday, tariff_period, quarter_of_hour.
#}
{{ config(materialized='table', engine='MergeTree()', order_by='interval_start_utc') }}

with bounds as (
    select
        toDateTime('{{ var("dim_interval_start_year") | int }}-01-01 00:00:00', 'UTC') as range_start,
        toDateTime('{{ (var("dim_interval_end_year") | int) + 1 }}-01-01 00:00:00', 'UTC') as range_end
),

hours as (
    select
        range_start
        + toIntervalHour(arrayJoin(range(dateDiff('hour', range_start, range_end)))) as hour_start
    from bounds
)

select
    toUInt64(formatDateTime(hour_start, '%Y%m%d%H%i', 'UTC')) as interval_key,
    hour_start as interval_start_utc,
    toTimeZone(hour_start, 'Europe/Tallinn') as interval_start_local,
    toDate(interval_start_local) as local_date,
    toHour(interval_start_local) as local_hour,
    toDayOfWeek(interval_start_local) as day_of_week,
    toBool(day_of_week >= 6) as is_weekend,
    toMonth(interval_start_local) as month,
    toYear(interval_start_local) as year,
    toISOWeek(interval_start_local) as iso_week,
    toLowCardinality(multiIf(
        month in (12, 1, 2), 'winter',
        month in (3, 4, 5), 'spring',
        month in (6, 7, 8), 'summer',
        'autumn'
    )) as season,
    -- Tallinn is 3 hours ahead of UTC in summer time and 2 hours otherwise.
    toBool(timeZoneOffset(interval_start_local) = 10800) as is_dst,
    toDateTime(now(), 'UTC') as loaded_at
from hours
