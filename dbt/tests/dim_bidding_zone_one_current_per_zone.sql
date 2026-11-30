{#
    Fails if any bidding zone does not have exactly one active (is_current = true) version,
    or if an active version has a non-null valid_to.
#}
select
    zone_code,
    countIf(is_current) as current_count,
    countIf(is_current and valid_to is not null) as current_with_end_count
from {{ ref('dim_bidding_zone') }}
group by zone_code
having current_count != 1
    or current_with_end_count > 0
