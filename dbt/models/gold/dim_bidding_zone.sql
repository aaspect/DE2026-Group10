{#
    Bidding zones dimension, SCD type 2: records both the historical 60-minute market regime
    (before 2025-09-30T22:00:00Z) and the current 15-minute market regime (from
    2025-09-30T22:00:00Z onward) for each configured zone. Rebuilt from the bidding_zones seed.
#}
{{ config(materialized='table', engine='MergeTree()', order_by='(zone_code, valid_from)') }}

select
    zone_key,
    zone_code,
    zone_name,
    mtu_minutes,
    parseDateTimeBestEffort(valid_from, 'UTC') as valid_from,
    parseDateTimeBestEffortOrNull(nullIf(valid_to, ''), 'UTC') as valid_to,
    is_current,
    toDateTime(now(), 'UTC') as loaded_at
from {{ ref('bidding_zones') }}
