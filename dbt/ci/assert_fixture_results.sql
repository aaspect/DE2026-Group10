-- Checks on the tables dbt built from bronze_open_meteo_weather.jsonl (30 bronze rows). Each
-- statement throws, and so fails the CI job, when a silver or gold rule did not hold. The dbt
-- tests already cover grain, keys and value ranges; these cover what was kept and what was not.

-- Silver holds one row per valid grain key: tallinn 9 hours (two overlapping archive loads),
-- tartu 5 hours x 2 forecast versions, parnu 6 hours, riga 1 hour.
SELECT throwIf(count() != 26, 'silver must hold 26 rows')
FROM silver.open_meteo_weather;

-- The document without hour_utc stays in bronze only.
SELECT throwIf(count() != 0, 'the row without hour_utc must not reach silver')
FROM silver.open_meteo_weather
WHERE location_key = 'narva';

-- Both forecast versions survive, and the hour before the issue time has a negative lead time.
SELECT throwIf(
    uniqExact(forecast_issued_utc) != 2 OR min(lead_time_h) >= 0,
    'silver must keep both tartu forecast versions, with a negative lead time'
)
FROM silver.open_meteo_weather
WHERE location_key = 'tartu' AND source_type = 'forecast';

-- Each impossible value became NULL and its row was kept.
SELECT throwIf(
    count() != 6
    OR countIf(wind_speed_ms IS NULL) != 1
    OR countIf(wind_direction_deg IS NULL) != 1
    OR countIf(shortwave_radiation_wm2 IS NULL) != 1
    OR countIf(direct_radiation_wm2 IS NULL) != 1
    OR countIf(cloud_cover_pct IS NULL) != 1
    OR countIf(precipitation_mm IS NULL) != 1,
    'silver must keep the 6 parnu rows with exactly one impossible value each set to NULL'
)
FROM silver.open_meteo_weather
WHERE location_key = 'parnu';

SELECT throwIf(count() != 1, 'the cloud cover of 150 % must be NULL in silver')
FROM silver.open_meteo_weather
WHERE location_key = 'parnu'
  AND interval_start_utc = '2026-11-10 04:00:00'
  AND cloud_cover_pct IS NULL;

-- A missing value stays missing.
SELECT throwIf(count() != 1, 'the null temperature must stay NULL in silver')
FROM silver.open_meteo_weather
WHERE location_key = 'tallinn'
  AND interval_start_utc = '2026-11-10 00:00:00'
  AND temperature_c IS NULL;

-- A location that is not configured reaches silver but not gold.
SELECT throwIf(
    (SELECT count() FROM silver.open_meteo_weather WHERE location_key = 'riga') != 1
    OR (SELECT count() FROM gold.fact_weather WHERE location_key = 'riga') != 0,
    'riga must be in silver and missing from fact_weather'
);

-- The mart holds observed weather only: tallinn 9 hours and parnu 6 hours.
SELECT throwIf(count() != 15, 'the mart must hold the 15 archive rows of configured locations')
FROM gold.mart_past_weather;

-- Where two archive loads overlap, the later one wins (11.4, not 1.4), and a whole-number
-- value (cloud cover 100, stored as Int64 in bronze) is read like any other.
SELECT throwIf(
    count() != 1,
    'the overlapping tallinn hour must carry the later load in the mart'
)
FROM gold.mart_past_weather
WHERE location_key = 'tallinn'
  AND interval_start_utc = '2026-11-10 04:00:00'
  AND temperature_c = 11.4
  AND cloud_cover_pct = 100
  AND loaded_at = '2026-11-13 00:10:00';


-- ---------------------------------------------------------------------------
-- Elering electricity prices fixture checks (147 bronze rows -> 140 silver, 104 gold)
-- ---------------------------------------------------------------------------

-- Bronze keeps every loaded row untouched, including the 5 invalid/out-of-bounds rows.
SELECT throwIf(count() != 147, 'bronze.elering_prices must retain all 147 rows')
FROM bronze.elering_prices;

-- Silver holds 140 valid deduplicated rows across the 4 uppercase zones; invalid rows are excluded.
SELECT throwIf(
    count() != 140
    OR uniqExact(zone_code) != 4
    OR countIf(zone_code NOT IN ('EE', 'FI', 'LV', 'LT')) != 0
    OR countIf(interval_start_utc = '2025-09-29 22:00:00') != 0,
    'silver.elering_prices must hold 140 valid rows across EE, FI, LV, LT'
)
FROM silver.elering_prices;

-- Negative and zero prices survive silver unchanged.
SELECT throwIf(
    countIf(interval_start_utc = '2025-09-30 03:00:00' AND price_eur_mwh = -25.5) != 1
    OR countIf(interval_start_utc = '2025-09-30 04:00:00' AND price_eur_mwh = 0) != 1,
    'silver.elering_prices must preserve negative (-25.5) and zero (0) prices'
)
FROM silver.elering_prices
WHERE zone_code = 'EE';

-- Newer loaded_at wins over older loaded_at.
SELECT throwIf(
    count() != 1,
    'newer loaded_at must win for overlapping EE 2025-09-30 10:00:00'
)
FROM silver.elering_prices
WHERE zone_code = 'EE'
  AND interval_start_utc = '2025-09-30 10:00:00'
  AND price_eur_mwh = 77.75
  AND loaded_at = '2025-10-02 11:00:00';

-- Same-second loaded_at tie is broken deterministically by larger run_id.
SELECT throwIf(
    count() != 1,
    'larger run_id must win same-second tie for FI 2025-09-30 10:00:00'
)
FROM silver.elering_prices
WHERE zone_code = 'FI'
  AND interval_start_utc = '2025-09-30 10:00:00'
  AND price_eur_mwh = 88.25
  AND run_id = toUUID('cccccccc-cccc-4ccc-8ccc-cccccccccccc');

-- dim_bidding_zone holds both SCD type 2 versions (60-min historical + 15-min current) per zone.
SELECT throwIf(
    count() != 8
    OR countIf(mtu_minutes = 60 AND NOT is_current AND valid_to = '2025-09-30 22:00:00') != 4
    OR countIf(mtu_minutes = 15 AND is_current AND valid_to IS NULL AND valid_from = '2025-09-30 22:00:00') != 4,
    'gold.dim_bidding_zone must hold 4 historical 60-min and 4 current 15-min rows'
)
FROM gold.dim_bidding_zone;

-- dim_interval is calendar-generated for default years 2024–2027 (35,064 UTC hours),
-- covering leap year 2024 (8,784 hours including 2024-02-29) and Europe/Tallinn DST transitions.
SELECT throwIf(
    min(interval_start_utc) != '2024-01-01 00:00:00'
    OR max(interval_start_utc) != '2027-12-31 23:00:00'
    OR count() != 35064
    OR countIf(toYear(interval_start_utc) = 2024) != 8784
    OR countIf(toDate(interval_start_utc) = '2024-02-29') != 24
    OR countIf(local_date = '2026-03-29') != 23
    OR countIf(local_date = '2026-03-29' AND local_hour = 3) != 0
    OR countIf(local_date = '2026-10-25') != 25
    OR countIf(local_date = '2026-10-25' AND local_hour = 3) != 2,
    'gold.dim_interval must span full years 2024–2027 (35064 hours) with leap year 2024 and Europe/Tallinn DST transitions'
)
FROM gold.dim_interval;

-- fact_price has 104 hourly rows: 92 pre-switch (60-min zone keys) and 12 post-switch (15-min zone keys).
SELECT throwIf(
    count() != 104
    OR countIf(z.mtu_minutes = 60) != 92
    OR countIf(z.mtu_minutes = 15) != 12,
    'gold.fact_price must link 92 pre-switch hours to 60-min keys and 12 post-switch hours to 15-min keys'
)
FROM gold.fact_price AS f
INNER JOIN gold.dim_bidding_zone AS z ON f.zone_key = z.zone_key;

-- Post-switch 15-minute slots aggregate to exact arithmetic mean and link to the 15-min zone_key.
SELECT throwIf(
    count() != 1,
    'gold.fact_price must aggregate EE 2025-09-30 22:00:00 to exact mean 10.0225 under zone_key=2'
)
FROM gold.fact_price
WHERE zone_key = 2
  AND interval_start_utc = '2025-09-30 22:00:00'
  AND abs(price_eur_mwh - 10.0225) < 1e-9;

-- Pre-switch hour 2025-09-30 21:00:00 links to the historical 60-min zone_key=1 for EE.
SELECT throwIf(
    count() != 1,
    'gold.fact_price must link EE 2025-09-30 21:00:00 to historical zone_key=1'
)
FROM gold.fact_price
WHERE zone_key = 1
  AND interval_start_utc = '2025-09-30 21:00:00';

-- Grid: checks on the tables dbt built from bronze_elering_system.jsonl (14 bronze rows, two
-- overlapping runs) and bronze_elering_system_plan.jsonl (10 bronze rows, two plan snapshots).

-- Silver keeps one row per interval that carries values: the frequency-only 5-minute row and
-- the row without an interval start stay in bronze, and the overlap of the two runs counts once.
-- The 2025 quarter-hour row that carries only solar production is kept.
SELECT throwIf(count() != 9, 'silver.elering_system must hold 9 rows')
FROM silver.elering_system;

-- Where the two runs overlap, the later load wins: it corrected consumption (1014, stored as
-- Int64 in bronze) and brought the solar value the first run did not have yet.
SELECT throwIf(count() != 1, 'the overlapping quarter hour must carry the later load')
FROM silver.elering_system
WHERE interval_start_utc = '2026-11-20 10:15:00'
  AND consumption_mw = 1014
  AND solar_production_mw = 34
  AND loaded_at = '2026-11-21 11:20:00';

-- A value outside its plausible band becomes NULL and the rest of its row is kept: the negative
-- consumption at 12:00 and the absurd AC balance (99999) at 13:00.
SELECT throwIf(count() != 2, 'out-of-band values must be NULL in silver, their rows kept')
FROM silver.elering_system
WHERE (
    interval_start_utc = '2026-11-20 12:00:00' AND consumption_mw IS NULL AND production_mw = 700
) OR (
    interval_start_utc = '2026-11-20 13:00:00' AND ac_balance_mw IS NULL AND consumption_mw = 900
);

-- The latest plan snapshot wins, an interval only the earlier snapshot has is kept, and the
-- unpublished interval at the end of the window is left out: 5 plan rows and 2 actual rows.
SELECT throwIf(
    countIf(series_type = 'plan') != 5
    OR countIf(series_type = 'actual') != 2
    OR countIf(interval_start_utc = '2026-11-20 10:00:00' AND consumption_mw = 1000) != 2
    OR countIf(interval_start_utc = '2026-11-22 10:00:00') != 0,
    'silver.elering_system_plan must hold the latest snapshot per interval and series'
)
FROM silver.elering_system_plan;

-- fact_grid has one row per hour per series: 5 actual hours and 2 plan hours.
SELECT throwIf(
    countIf(series_type = 'actual') != 5 OR countIf(series_type = 'plan') != 2,
    'fact_grid must hold 5 actual and 2 plan rows'
)
FROM gold.fact_grid;

-- Four quarter hours become their hourly average, and the renewable share is derived from the
-- hourly renewable production and production (100 * 415 / 915).
SELECT throwIf(count() != 1, 'the 10:00 actual hour must be the average of its quarter hours')
FROM gold.fact_grid
WHERE series_type = 'actual'
  AND interval_key = 202611201000
  AND consumption_mw = 1016
  AND production_mw = 915
  AND solar_production_mw = 34.5
  AND round(renewable_share_pct, 2) = 45.36;

-- Before 27 November 2025 the hourly values pass through unchanged, while solar production,
-- delivered per quarter hour, is averaged over the rows the hour has (0 and 2).
SELECT throwIf(count() != 1, 'the 2025 hour must keep its hourly values and average its solar')
FROM gold.fact_grid
WHERE series_type = 'actual'
  AND interval_key = 202511201000
  AND consumption_mw = 950
  AND solar_production_mw = 1;

-- No share without production, and none when renewable production exceeds production.
SELECT throwIf(count() != 2, 'the renewable share must be NULL when it cannot be derived')
FROM gold.fact_grid
WHERE series_type = 'actual'
  AND interval_key IN (202611201100, 202611201300)
  AND renewable_share_pct IS NULL;

-- Plan rows carry consumption and production only.
SELECT throwIf(count() != 1, 'the 10:00 plan hour must be the average of the latest snapshot')
FROM gold.fact_grid
WHERE series_type = 'plan'
  AND interval_key = 202611201000
  AND consumption_mw = 1012
  AND production_mw = 906
  AND renewable_production_mw IS NULL
  AND renewable_share_pct IS NULL;
