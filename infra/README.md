# Data Dictionary

The warehouse has three layers, each a ClickHouse database:

| Layer | Holds | Created by | Written by |
|---|---|---|---|
| `bronze` | raw data as ingested, append-only | init scripts in [clickhouse/init/](clickhouse/init/) (`03_*.sql`, `04_*.sql`, `05_*.sql`), once, on a fresh data volume | the ingestion jobs |
| `silver` | cleaned, typed, deduplicated data | dbt ([../dbt/](../dbt/)) | dbt |
| `gold` | facts, dimensions and marts | dbt | dbt |

The init scripts also create the read-only account Superset uses. It can read `gold` and nothing
else. All timestamps are UTC (`DateTime('UTC')`); local time (Europe/Tallinn) appears only in
`gold.dim_interval` and `gold.mart_past_weather`.

The weather, Elering electricity price and Elering grid tables below are described as built.

```text
open_meteo job ──INSERT──► bronze.open_meteo_weather      elering_prices job ──INSERT──► bronze.elering_prices
                                 │                                                               │
dbt seed (locations) ──► silver.weather_locations         dbt seed (zones) ──► silver.bidding_zones
                         silver.open_meteo_weather                             silver.elering_prices
                                 │                                                       │
               ┌─────────────────┴───────────────┐                   ┌───────────────────┴──────────────┐
               ▼                                 ▼                   ▼                                  ▼
       gold.dim_location                 gold.fact_weather    gold.fact_price                 gold.dim_bidding_zone
               │                                 │    ▲         ▲
               │                                 │    │ (FK)    │ (FK)
               │                                 │  gold.dim_interval (calendar-generated, 2024–2027)
               │                                 │    │
               └────────────────┬────────────────┴────┘
                                ▼
                       gold.mart_past_weather ──► Superset "Past weather" dashboard

elering_grid job ──INSERT──► bronze.elering_system        bronze.elering_system_plan
                                   │ dbt: read JSON paths, cast, deduplicate (latest load / snapshot)
                            silver.elering_system         silver.elering_system_plan
                                   └──────────────┬────────────────┘
                                                  ▼ hourly average, renewable share
                                           gold.fact_grid ──► gold.dim_interval (FK, by interval_key)
```

Each Airflow pipeline builds and tests only its own data source's models plus shared
`gold.dim_interval` (with `indirect_selection: cautious` in
[../dbt/dbt_project.yml](../dbt/dbt_project.yml) so no pipeline triggers another's models or
cross-table `relationships` tests), serialised via the 1-slot `dbt_build` pool:

- **`open_meteo_weather`**: `build_silver` builds `silver.weather_locations` and
  `silver.open_meteo_weather`; `build_gold` builds `gold.dim_location`, `gold.dim_interval`,
  `gold.fact_weather`, and `gold.mart_past_weather`.
- **`elering_prices`**: `build_silver` builds `silver.bidding_zones` and `silver.elering_prices`;
  `build_gold` builds `gold.dim_bidding_zone`, `gold.dim_interval`, and `gold.fact_price`.
- **`elering_grid`**: `build_silver` builds `silver.elering_system` and
  `silver.elering_system_plan`; `build_gold` builds `gold.dim_interval` and `gold.fact_grid`.

## bronze.open_meteo_weather

Hourly Open-Meteo weather exactly as the ingestion job produced it. DDL:
[clickhouse/init/03_bronze_open_meteo_weather.sql](clickhouse/init/03_bronze_open_meteo_weather.sql).

| Name | Type | Description |
|---|---|---|
| record | JSON | The whole record as a native JSON document: every key and value of one run-file line (listed below) |
| run_id | UUID | The run that loaded the row; copied from `record.run_id` |
| source_type | LowCardinality(String) | `forecast` or `archive`; copied from the record |
| loaded_at | DateTime('UTC') | When the run built its records; the same for every row of a run |

- **Grain**: one row per location per hour per run. The same hour repeats across runs.
- **Reading `record`**: paths are sub-columns, e.g. `record.location_id`. Cast them when reading:
  `CAST(record.hour_utc, 'Nullable(String)')`, `CAST(record.temperature_2m_c, 'Nullable(Float64)')`.
  Timestamps inside the document are strings, numbers are stored as `Int64` or `Float64`, and a
  `null` value or a missing key reads as `NULL`.
- **Keys in `record`**: `location_id`, `hour_utc`, `source_type`, `forecast_version_at`,
  `temperature_2m_c`, `wind_speed_10m_ms`, `wind_direction_10m_deg`, `shortwave_radiation_wm2`,
  `direct_radiation_wm2`, `cloud_cover_pct`, `precipitation_mm`, `grid_latitude`,
  `grid_longitude`, `grid_elevation_m`, `run_id`, `loaded_at`.
- **Append-only**: the job only inserts. One run is one `INSERT`, so its rows all appear or none
  do. Partitioned by month of `loaded_at`, sorted by `(source_type, loaded_at, run_id)`.
- **Freshness**: dbt warns when the newest `loaded_at` is more than 6 hours old
  (`dbt source freshness`, the `check_bronze_freshness` task).
- **Changing the table**: init scripts run only on an empty volume, so a DDL change needs a
  migration or `make reset`.

## silver.weather_locations

The weather locations, a dbt seed ([../dbt/seeds/silver/weather_locations.csv](../dbt/seeds/silver/weather_locations.csv))
copied from `ingestion/open_meteo/locations.toml`. A pytest keeps the two files equal.

| Name | Type | Description |
|---|---|---|
| location_key | String | Location id from the configuration, e.g. `tallinn`. Unique, not null |
| location_name | String | Display name, e.g. `Pärnu` |
| latitude | Float64 | Latitude of the configured point |
| longitude | Float64 | Longitude of the configured point |
| zone_code | LowCardinality(String) | Bidding zone, e.g. `EE` |
| location_role | LowCardinality(String) | `demand`, `solar` or `wind` |

## silver.open_meteo_weather

Bronze weather, typed, renamed, cleaned and deduplicated. Rebuilt in full on every dbt run.

| Name | Type | From `record` key | Description |
|---|---|---|---|
| location_key | String | location_id | Configured location id |
| interval_start_utc | DateTime('UTC') | hour_utc | Start of the hour |
| source_type | LowCardinality(String) | source_type | `forecast` or `archive` |
| forecast_issued_utc | Nullable(DateTime('UTC')) | forecast_version_at | Forecast version (when it was retrieved); `NULL` for archive |
| lead_time_h | Nullable(Int32) | derived | Whole hours from `forecast_issued_utc` to `interval_start_utc`, rounded down; can be negative; `NULL` for archive |
| temperature_c | Nullable(Float64) | temperature_2m_c | Air temperature at 2 m, °C; as delivered |
| wind_speed_ms | Nullable(Float64) | wind_speed_10m_ms | Wind speed at 10 m, m/s; `NULL` if delivered `< 0` |
| wind_direction_deg | Nullable(Float64) | wind_direction_10m_deg | Wind direction at 10 m; `NULL` if delivered outside 0–360 |
| shortwave_radiation_wm2 | Nullable(Float64) | shortwave_radiation_wm2 | Global horizontal radiation, W/m², mean over the preceding hour; `NULL` if delivered `< 0` |
| direct_radiation_wm2 | Nullable(Float64) | direct_radiation_wm2 | Direct radiation, W/m², mean over the preceding hour; `NULL` if delivered `< 0` |
| cloud_cover_pct | Nullable(Float64) | cloud_cover_pct | Total cloud cover, %; `NULL` if delivered outside 0–100 |
| precipitation_mm | Nullable(Float64) | precipitation_mm | Precipitation, mm, sum over the preceding hour; `NULL` if delivered `< 0` |
| grid_latitude | Nullable(Float64) | grid_latitude | Latitude of the provider's grid point |
| grid_longitude | Nullable(Float64) | grid_longitude | Longitude of the provider's grid point |
| grid_elevation_m | Nullable(Float64) | grid_elevation_m | Elevation of the provider's grid point, m |
| run_id | UUID | bronze column | The run whose load supplied the row |
| loaded_at | DateTime('UTC') | bronze column | When that load was made |

- **Grain**: one row per (`location_key`, `interval_start_utc`, `source_type`,
  `forecast_issued_utc`). When bronze holds a grain key more than once, the row with the latest
  `loaded_at` wins, and the largest `run_id` breaks a tie.
- **Cleaning**: a physically impossible value becomes `NULL` and the rest of the row is kept, so
  one bad provider value cannot fail the build.
- **Left out** (they stay in bronze): rows whose location, hour or source type is missing or
  unparsable, and forecast rows without a forecast version.
- **Tests**: the grain is unique; keys, `run_id` and `loaded_at` are not null; `source_type` is
  `forecast` or `archive`; the six cleaned values are within their limits.

## gold.dim_location

One row per configured weather location. SCD type 1: rebuilt from `silver.weather_locations` on
every dbt run, so a configuration change overwrites the old values.

| Name | Type | Description |
|---|---|---|
| location_key | String | Primary key; the configured location id. Unique, not null (tested) |
| location_name | String | Display name |
| latitude | Float64 | Configured point, not the provider's grid point |
| longitude | Float64 | Configured point, not the provider's grid point |
| zone_code | LowCardinality(String) | Bidding zone |
| location_role | LowCardinality(String) | `demand`, `solar` or `wind` |
| loaded_at | DateTime('UTC') | When dbt built the row |

## gold.dim_interval

Standalone calendar-generated time dimension at 60-minute grain with zero upstream bronze or silver
dependencies: one row per contiguous UTC hour from `00:00:00 UTC` on 1 January of
`dim_interval_start_year` through `23:00:00 UTC` on 31 December of `dim_interval_end_year`.
Defaults to `2024`–`2027` inclusive (`35,064` UTC hours, covering leap year `2024` and non-leap
years `2025`–`2027`) via `vars:` in [../dbt/dbt_project.yml](../dbt/dbt_project.yml) and can be
overridden at build time with `--vars`. Populates the full configured calendar span even when all
bronze and silver tables are empty. Local attributes are Europe/Tallinn.

| Name | Type | Description |
|---|---|---|
| interval_key | UInt64 | Primary key; the UTC start as `YYYYMMDDhhmm`, e.g. `202611140000`. Unique, not null (tested) |
| interval_start_utc | DateTime('UTC') | Start of the hour. Unique, not null (tested) |
| interval_start_local | DateTime('Europe/Tallinn') | The same moment in Tallinn time |
| local_date | Date | Tallinn date |
| local_hour | UInt8 | Tallinn hour, 0–23 |
| day_of_week | UInt8 | 1 = Monday … 7 = Sunday |
| is_weekend | Bool | Saturday or Sunday |
| month | UInt8 | Tallinn month |
| year | UInt16 | Tallinn year |
| iso_week | UInt8 | ISO week number |
| season | LowCardinality(String) | `winter` (Dec–Feb), `spring` (Mar–May), `summer` (Jun–Aug), `autumn` (Sep–Nov) |
| is_dst | Bool | Tallinn is on summer time (UTC+3) |
| loaded_at | DateTime('UTC') | When dbt built the row |

Every UTC hour appears once. On the autumn clock change local hour 3 appears twice on one local
date; on the spring change local hour 3 does not appear. Not built yet: `is_ee_holiday`,
`tariff_period`, `quarter_of_hour`.

## gold.fact_weather

Hourly weather values, forecast and observed, for the locations in `dim_location`.

| Name | Type | Description |
|---|---|---|
| interval_key | UInt64 | Foreign key to `dim_interval` |
| location_key | String | Foreign key to `dim_location` |
| interval_start_utc | DateTime('UTC') | Start of the hour; kept for range filters without a join |
| source_type | LowCardinality(String) | `forecast` or `archive` |
| forecast_issued_utc | Nullable(DateTime('UTC')) | Forecast version; `NULL` for archive |
| lead_time_h | Nullable(Int32) | Hours from the forecast issue time to the hour; `NULL` for archive |
| temperature_c | Nullable(Float64) | Air temperature at 2 m, °C |
| wind_speed_ms | Nullable(Float64) | Wind speed at 10 m, m/s |
| wind_direction_deg | Nullable(Float64) | Wind direction at 10 m, 0–360° |
| shortwave_radiation_wm2 | Nullable(Float64) | Global horizontal radiation, W/m², mean over the preceding hour |
| direct_radiation_wm2 | Nullable(Float64) | Direct radiation, W/m², mean over the preceding hour |
| cloud_cover_pct | Nullable(Float64) | Total cloud cover, 0–100 % |
| precipitation_mm | Nullable(Float64) | Precipitation, mm, sum over the preceding hour |
| loaded_at | DateTime('UTC') | When the values were loaded into bronze |

- **Grain**: one row per location per hour per source type per forecast version. Archive rows
  have no forecast version.
- Silver rows for a location that is not in `dim_location` are left out.
- **Tests**: the grain is unique; `interval_key`, `location_key`, `interval_start_utc` and
  `source_type` are not null; every `interval_key` exists in `dim_interval` and every
  `location_key` in `dim_location`.

## gold.mart_past_weather

Observed (archive) weather, hourly, with location and local-time attributes joined in. The only
table the Superset "Past weather" dashboard reads, so changing or removing a column breaks the
dashboard's dataset.

| Name | Type | Description |
|---|---|---|
| location_key | String | Configured location id |
| location_name | String | Display name; the dashboard's filter and series label |
| location_role | LowCardinality(String) | `demand`, `solar` or `wind` |
| zone_code | LowCardinality(String) | Bidding zone |
| interval_start_utc | DateTime('UTC') | Start of the hour; the dashboard's time column |
| interval_start_local | DateTime('Europe/Tallinn') | The same moment in Tallinn time |
| local_date | Date | Tallinn date |
| local_hour | UInt8 | Tallinn hour, 0–23 |
| day_of_week | UInt8 | 1 = Monday |
| is_weekend | Bool | True on Saturday and Sunday (Tallinn date) |
| temperature_c | Nullable(Float64) | Air temperature at 2 m, °C |
| wind_speed_ms | Nullable(Float64) | Wind speed at 10 m, m/s |
| wind_direction_deg | Nullable(Float64) | Wind direction at 10 m, 0–360° |
| shortwave_radiation_wm2 | Nullable(Float64) | Global horizontal radiation, W/m², mean over the preceding hour |
| direct_radiation_wm2 | Nullable(Float64) | Direct radiation, W/m², mean over the preceding hour |
| cloud_cover_pct | Nullable(Float64) | Total cloud cover, 0–100 % |
| precipitation_mm | Nullable(Float64) | Precipitation, mm, sum over the preceding hour |
| loaded_at | DateTime('UTC') | When the shown value was loaded into bronze |

- **Grain**: one row per location per observed hour; forecasts never appear. Not pre-aggregated:
  the dashboard aggregates as needed.
- `NULL` in a value column means the provider gave no value or silver removed an impossible one.
- **Tests**: the grain is unique; `location_key` and `interval_start_utc` are not null.

## bronze.elering_prices

Raw Elering day-ahead electricity prices exactly as the ingestion job produced them. DDL:
[clickhouse/init/04_bronze_elering_prices.sql](clickhouse/init/04_bronze_elering_prices.sql).

| Name | Type | Description |
|---|---|---|
| record | JSON | Native JSON document holding all six raw record keys as delivered |
| run_id | UUID | The run that loaded the row; copied from `record.run_id` |
| mode | LowCardinality(String) | `daily` or `backfill`; copied from `record.mode` |
| loaded_at | DateTime('UTC') | When the run built its records; identical across all rows of a run |

- **Grain**: one row per bidding zone per delivered market interval per run. The same interval may
  repeat across runs.
- **Keys in `record`**: `zone_code` (lower-case provider code, e.g. `"ee"`), `interval_start_utc`
  (ISO-8601 UTC string), `price_eur_mwh` (number, negative and zero values preserved), `mode`,
  `run_id`, `loaded_at`.
- **Append-only**: the job only inserts. One run is one atomic `INSERT ... FORMAT JSONEachRow`
  statement. Partitioned by month of `loaded_at`, sorted by `(mode, loaded_at, run_id)`.
- **Freshness**: dbt warns when the newest `loaded_at` is more than 26 hours old
  (`dbt source freshness`, the `check_bronze_freshness` task).

## silver.bidding_zones

Bidding-zone SCD type 2 reference seed ([../dbt/seeds/silver/bidding_zones.csv](../dbt/seeds/silver/bidding_zones.csv))
derived from `ingestion/elering_prices/bidding_zones.toml` (two rows per zone: historical 60-min
and current 15-min regimes split at `2025-09-30T22:00:00Z`). A pytest keeps the two files in sync.

| Name | Type | Description |
|---|---|---|
| zone_key | UInt32 | Deterministic surrogate key per zone version (`1`–`8`). Unique, not null |
| zone_code | LowCardinality(String) | Uppercase bidding zone code (`EE`, `FI`, `LV`, `LT`) |
| zone_name | String | Display name (`Estonia`, `Finland`, `Latvia`, `Lithuania`) |
| mtu_minutes | UInt8 | Market time unit in minutes (`60` or `15`) |
| valid_from | String | ISO-8601 UTC inclusive start of regime |
| valid_to | Nullable(String) | ISO-8601 UTC exclusive end of regime; `NULL` for current regime |
| is_current | Bool | `false` for historical 60-min rows, `true` for current 15-min rows |

## silver.elering_prices

Bronze electricity prices, typed, standardized, cleaned, and deduplicated at delivered market
resolution (60-minute before `2025-09-30T22:00:00Z`, 15-minute from `2025-09-30T22:00:00Z`
onward). Rebuilt in full on every dbt run.

| Name | Type | From `record` key | Description |
|---|---|---|---|
| zone_code | LowCardinality(String) | `upper(trim(record.zone_code))` | Standardized uppercase bidding zone code (`EE`, `FI`, `LV`, `LT`) |
| interval_start_utc | DateTime('UTC') | `record.interval_start_utc` | Start of the delivered market interval |
| price_eur_mwh | Float64 | `record.price_eur_mwh` | Day-ahead price in EUR/MWh within `[-500, 5000]`; negative and zero values preserved |
| run_id | UUID | bronze column | Run identifier of the winning load |
| loaded_at | DateTime('UTC') | bronze column | UTC load timestamp of the winning load |

- **Grain**: one row per (`zone_code`, `interval_start_utc`). Deduplicated by
  `ORDER BY loaded_at DESC, run_id DESC LIMIT 1 BY zone_code, interval_start_utc`.
- **Excluded rows** (stay untouched in bronze): rows with unknown/missing `zone_code`, unparsable
  `interval_start_utc`, or null/non-finite/out-of-bounds `price_eur_mwh` outside `[-500, 5000]`.
- **Tests**: unique grain; all columns `not_null`; `zone_code` in `[EE, FI, LV, LT]`;
  `price_eur_mwh` within `[-500, 5000]`.

## gold.dim_bidding_zone

Bidding-zone dimension (SCD type 2) recording both 60-minute and 15-minute market regimes per
configured zone. Rebuilt from `silver.bidding_zones` on every dbt run.

| Name | Type | Description |
|---|---|---|
| zone_key | UInt32 | Primary key; surrogate key per zone version. Unique, not null (tested) |
| zone_code | LowCardinality(String) | Natural key (`EE`, `FI`, `LV`, `LT`) |
| zone_name | String | Display name |
| mtu_minutes | UInt8 | Market time unit in minutes (`60` or `15`) |
| valid_from | DateTime('UTC') | Inclusive UTC start of version validity |
| valid_to | Nullable(DateTime('UTC')) | Exclusive UTC end of version validity; `NULL` for active version |
| is_current | Bool | `true` for active version, `false` for historical |
| loaded_at | DateTime('UTC') | When dbt built the row |

- **SCD-2 tests**: `dim_bidding_zone_no_overlapping_windows` and
  `dim_bidding_zone_one_current_per_zone`.

## gold.fact_price

Hourly day-ahead electricity prices by bidding zone. Pre-switch 60-minute prices pass through
unchanged; post-switch 15-minute prices are averaged per UTC hour. Linked to the historically
valid `dim_bidding_zone` version via `[valid_from, valid_to)`.

| Name | Type | Description |
|---|---|---|
| interval_key | UInt64 | Foreign key to `dim_interval` (`YYYYMMDDhhmm` UTC) |
| zone_key | UInt32 | Foreign key to historically valid `dim_bidding_zone` version |
| interval_start_utc | DateTime('UTC') | Start of the 60-minute UTC interval (`toStartOfHour`) |
| price_eur_mwh | Float64 | Hourly price (pre-switch) or arithmetic mean of available valid 15-min slots (post-switch) |
| loaded_at | DateTime('UTC') | Latest silver `loaded_at` among intervals contributing to that hour |

- **Grain**: one row per bidding zone per 60-minute UTC interval.
- **Tests**: unique `(zone_key, interval_key)` and `(zone_key, interval_start_utc)`; all columns
  `not_null`; foreign keys to `dim_interval` and `dim_bidding_zone`; `price_eur_mwh` within
  `[-500, 5000]`; `fact_price_complete_interior_days` (24 hourly rows per active zone for every
  interior UTC day).

## bronze.elering_system

Elering's actual grid feed for Estonia (`/api/system`) exactly as the ingestion job produced it.
DDL: [clickhouse/init/05_bronze_elering_grid.sql](clickhouse/init/05_bronze_elering_grid.sql).

| Name | Type | Description |
|---|---|---|
| record | JSON | The whole record as a native JSON document |
| run_id | UUID | The run that loaded the row; copied from `record.run_id` |
| loaded_at | DateTime('UTC') | When the run built its records; the same for every row of a run |

- **Grain**: one row per delivered 5-minute row per run. The same interval repeats across runs,
  because every hourly run re-fetches the last 48 hours. Within a run each interval is stored
  once: Elering delivers some intervals twice with identical content (early October 2025), and
  the job keeps one copy. Copies that differ fail the run.
- **Keys in `record`**: `interval_start_utc`, `consumption_mw`, `production_mw`,
  `renewable_production_mw`, `solar_production_mw`, `losses_mw`, `system_balance_mw`,
  `ac_balance_mw`, `frequency_hz`, `run_id`, `loaded_at`. Values are average MW over the
  interval and Hz, as delivered.
- **What is filled**: `frequency_hz` on every row. The other values only on rows that start a
  quarter hour. Before 27 November 2025 they are filled only on rows that start a full hour,
  except `solar_production_mw`, which is delivered per quarter hour throughout.
  `solar_production_mw` arrives about a day late. `losses_mw` is delivered empty. Elering does not deliver a renewable share; it is derived
  in `gold.fact_grid`.
- **Append-only**: the job only inserts. One run is one `INSERT`, so its rows all appear or none
  do. Partitioned by month of `loaded_at`, sorted by `(loaded_at, run_id)`.
- **Freshness**: dbt warns when the newest `loaded_at` is more than 3 hours old.

## bronze.elering_system_plan

Elering's plan feed for Estonia (`/api/system/with-plan`) as ingested. Same DDL file.

| Name | Type | Description |
|---|---|---|
| record | JSON | The whole record as a native JSON document |
| run_id | UUID | The run that loaded the row; copied from `record.run_id` |
| retrieved_at | DateTime('UTC') | When the run fetched the plan; identifies the plan version, because the feed has none |
| loaded_at | DateTime('UTC') | When the run built its records |

- **Grain**: one row per interval per series type per run. Every run is one snapshot of the plan
  and all snapshots are kept, so plan revisions stay visible here.
- **Keys in `record`**: `interval_start_utc`, `series_type` (`plan`, or `actual` for Elering's
  `real` series), `consumption_mw`, `production_mw`, `retrieved_at`, `run_id`, `loaded_at`.
- A backfill holds one plan version per past interval: Elering only serves its latest plan.
- **Append-only**, partitioned by month of `loaded_at`, sorted by
  `(retrieved_at, loaded_at, run_id)`. Freshness as above.

## silver.elering_system

Bronze actual values, typed and deduplicated. Rebuilt in full on every dbt run.

| Name | Type | Description |
|---|---|---|
| interval_start_utc | DateTime('UTC') | Start of the interval |
| consumption_mw | Nullable(Float64) | Consumption, average MW; `NULL` if delivered outside 0 to 3000 |
| production_mw | Nullable(Float64) | Total production, average MW; `NULL` if delivered outside 0 to 3000 |
| renewable_production_mw | Nullable(Float64) | Renewable production, average MW; `NULL` if delivered outside 0 to 3000 |
| solar_production_mw | Nullable(Float64) | Solar production, average MW; `NULL` if delivered outside 0 to 3000 or not published yet |
| losses_mw | Nullable(Float64) | Grid losses as delivered; in practice `NULL` |
| system_balance_mw | Nullable(Float64) | System balance, MW; can be negative; `NULL` if delivered outside -3000 to 3000 |
| ac_balance_mw | Nullable(Float64) | Balance on the AC cross-border connections, MW; can be negative; `NULL` if delivered outside -3000 to 3000 |
| frequency_hz | Nullable(Float64) | Grid frequency at the interval start, Hz |
| run_id | UUID | The run whose load supplied the row |
| loaded_at | DateTime('UTC') | When that load was made |

- **Grain**: one row per `interval_start_utc`, at the delivered resolution: a quarter hour.
  Before 27 November 2025 only solar production is delivered per quarter hour and the other
  values per hour, so the rows between full hours carry solar production alone there. The
  latest `loaded_at` wins, and the largest `run_id`
  breaks a tie. This is what makes re-running a window idempotent.
- **Left out** (they stay in bronze): the 5-minute rows with only the frequency filled, and rows
  without a usable interval start.
- **Cleaning**: a value outside its plausible band becomes `NULL` and the rest of the row is
  kept. The tests use the same bands, so a faulty provider value cannot fail a build.
- **Tests**: the grain is unique; `interval_start_utc`, `run_id` and `loaded_at` are not null;
  consumption and production values are within 0 to 3000, balances within -3000 to 3000.

## silver.elering_system_plan

Bronze plan snapshots, typed and reduced to the latest snapshot per interval.

| Name | Type | Description |
|---|---|---|
| interval_start_utc | DateTime('UTC') | Start of the interval |
| series_type | LowCardinality(String) | `plan` or `actual` |
| consumption_mw | Nullable(Float64) | Planned or measured consumption, average MW |
| production_mw | Nullable(Float64) | Planned or measured production, average MW |
| retrieved_at | DateTime('UTC') | When the winning snapshot was fetched |
| run_id | UUID | The run whose load supplied the row |
| loaded_at | DateTime('UTC') | When that load was made |

- **Grain**: one row per (`interval_start_utc`, `series_type`). The latest `retrieved_at` wins,
  then `loaded_at`, then the largest `run_id`. Earlier plan versions stay in bronze.
- **Left out**: intervals for which the latest snapshot has neither value (the unpublished end of
  the plan window), and rows without a usable key.
- **Tests**: the grain is unique; keys, `retrieved_at`, `run_id` and `loaded_at` are not null;
  `series_type` is `plan` or `actual`; both values are within 0 to 3000 (values outside become
  `NULL` in this model).

## gold.fact_grid

Estonian grid values per hour, measured and planned.

| Name | Type | Description |
|---|---|---|
| interval_key | UInt64 | Foreign key to `dim_interval` (`YYYYMMDDhhmm`) |
| interval_start_utc | DateTime('UTC') | Start of the hour; kept for range filters without a join |
| series_type | LowCardinality(String) | `actual` or `plan` |
| consumption_mw | Nullable(Float64) | Consumption, average MW over the hour |
| production_mw | Nullable(Float64) | Total production, average MW over the hour |
| renewable_production_mw | Nullable(Float64) | Renewable production, average MW; `NULL` for plan rows |
| solar_production_mw | Nullable(Float64) | Solar production, average MW; `NULL` for plan rows and for the most recent day |
| system_balance_mw | Nullable(Float64) | System balance, average MW; `NULL` for plan rows |
| ac_balance_mw | Nullable(Float64) | AC cross-border balance, average MW; `NULL` for plan rows |
| renewable_share_pct | Nullable(Float64) | Derived: 100 × `renewable_production_mw` / `production_mw` of the hour |
| loaded_at | DateTime('UTC') | When the newest value of the hour was loaded into bronze |

- **Grain**: one row per 60-minute interval per `series_type`, Estonia only.
- **Sources**: `actual` rows come from `silver.elering_system` (the actual feed), which has every
  measure; the plan feed's own actual series stays in silver. `plan` rows come from the latest
  plan snapshot in `silver.elering_system_plan` and only have consumption and production.
- **Aggregation**: quarter-hour values are averaged to the hour. The average MW over one hour
  equals the hour's energy in MWh, so daily energy is `sum(consumption_mw)` with factor 1.
  An hour with fewer than four delivered quarter hours is the average of those it has.
- **`renewable_share_pct`** is `NULL` for plan rows, for hours without production, and when
  renewable production exceeds production.
- **Storage**: rebuilt in full from silver on every run, into a `MergeTree` sorted by the grain
  `(series_type, interval_start_utc)`, like `fact_price`. Queries need no `FINAL`, and it is not
  allowed on a plain `MergeTree`.
- **Tests**: the grain is unique; keys are not null; `series_type` is `actual` or `plan`; every
  `interval_key` exists in `dim_interval`; MW values are within 0 to 3000 (balances −3000 to
  3000) and the share within 0 to 100. Silver already enforces these bands, so the tests guard
  the transformation, not the provider.
