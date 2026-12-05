{#
    Fails if any two SCD type 2 versions of the same bidding zone have overlapping validity
    windows, or if any version has valid_to <= valid_from.
#}
select
    a.zone_code,
    a.zone_key as first_zone_key,
    b.zone_key as second_zone_key
from {{ ref('dim_bidding_zone') }} as a
inner join {{ ref('dim_bidding_zone') }} as b
    on a.zone_code = b.zone_code
   and a.zone_key < b.zone_key
where a.valid_from < coalesce(b.valid_to, toDateTime('2100-01-01 00:00:00', 'UTC'))
  and b.valid_from < coalesce(a.valid_to, toDateTime('2100-01-01 00:00:00', 'UTC'))
union all
select
    zone_code,
    zone_key as first_zone_key,
    zone_key as second_zone_key
from {{ ref('dim_bidding_zone') }}
where valid_to is not null
  and valid_to <= valid_from
