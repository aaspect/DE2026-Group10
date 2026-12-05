-- 1. Cheapest consecutive 3-hour window on a given day, and the cost of consuming 10 kWh in it. 3 hours = 3 intervals (frame 0..2)
SELECT
  window_start,
  round(avg_price, 2) AS avg_price_eur_mwh,
  round(10 / 1000 * avg_price, 3) AS cost_eur
FROM (
  SELECT
    i.interval_start_local AS window_start,
    avg(f.price_eur_mwh) OVER w AS avg_price,
    count() OVER w AS intervals
  FROM gold.fact_price AS f
  JOIN gold.dim_interval AS i ON f.interval_key = i.interval_key
  JOIN gold.dim_bidding_zone AS z ON f.zone_key = z.zone_key
  WHERE z.zone_code = 'EE' AND i.local_date = '2026-09-15'
  WINDOW w AS (ORDER BY f.interval_start_utc ROWS BETWEEN CURRENT ROW AND 2 FOLLOWING)
)
WHERE intervals = 3
ORDER BY avg_price
LIMIT 1;



-- 2. How wind speed and solar radiation relate to price and renewable production. Correlation: -1 = moves opposite, 0 = none, 1 = together.
WITH weather AS (
  SELECT
    interval_start_utc AS hour_utc,
    avg(wind_speed_ms) AS wind,
    avg(shortwave_radiation_wm2) AS radiation
  FROM gold.fact_weather
  WHERE source_type = 'archive'
  GROUP BY hour_utc
)
SELECT
  round(corr(w.wind, p.price_eur_mwh), 2) AS wind_vs_price,
  round(corr(w.wind, g.renewable_production_mw), 2) AS wind_vs_renewable_production,
  round(corr(w.radiation, p.price_eur_mwh), 2) AS radiation_vs_price,
  round(corr(w.radiation, g.solar_production_mw), 2) AS radiation_vs_solar_production
FROM gold.fact_grid AS g
JOIN gold.fact_price AS p ON p.interval_key = g.interval_key
JOIN gold.dim_bidding_zone AS z ON p.zone_key = z.zone_key
JOIN weather AS w ON w.hour_utc = g.interval_start_utc
WHERE g.series_type = 'actual' AND z.zone_code = 'EE';



-- 3. Daily consumption against the same weekday last year (364 days earlier) and the average of the previous 28 days.
WITH daily AS (
  SELECT
    i.local_date AS day,
    sum(g.consumption_mw) * 1 AS mwh
  FROM gold.fact_grid AS g
  JOIN gold.dim_interval AS i ON g.interval_key = i.interval_key
  WHERE g.series_type = 'actual' AND i.local_date < today()
  GROUP BY day
)
SELECT
  day,
  round(mwh) AS consumption_mwh,
  round(anyOrNull(mwh) OVER (ORDER BY day RANGE BETWEEN 364 PRECEDING AND 364 PRECEDING)) AS same_weekday_last_year_mwh,
  round(avgOrNull(mwh) OVER (ORDER BY day RANGE BETWEEN 28 PRECEDING AND 1 PRECEDING)) AS trailing_4w_avg_mwh
FROM daily
ORDER BY day DESC
LIMIT 30;



-- 4. Best hours for a homeowner with solar and storage to sell to the grid: the three highest-priced hours per season, last 12 months
SELECT
  i.season,
  i.local_hour,
  round(avg(f.price_eur_mwh), 2) AS avg_price_eur_mwh
FROM gold.fact_price AS f
JOIN gold.dim_interval AS i ON f.interval_key = i.interval_key
JOIN gold.dim_bidding_zone AS z ON f.zone_key = z.zone_key
WHERE z.zone_code = 'EE'
  AND i.local_date >= today() - INTERVAL 1 YEAR
  AND i.local_date < today()
GROUP BY i.season, i.local_hour
ORDER BY i.season, avg_price_eur_mwh DESC
LIMIT 3 BY i.season;



-- 5. Accuracy of planned consumption and production against actual, by month and hour of day. MAE = mean absolute error.
SELECT
  i.month,
  i.local_hour,
  round(avg(abs(p.consumption_mw - a.consumption_mw)), 1) AS consumption_mae_mw,
  round(avg(abs(p.production_mw - a.production_mw)), 1) AS production_mae_mw
FROM gold.fact_grid AS a
JOIN gold.fact_grid AS p ON a.interval_key = p.interval_key
JOIN gold.dim_interval AS i ON a.interval_key = i.interval_key
WHERE a.series_type = 'actual' AND p.series_type = 'plan'
GROUP BY i.month, i.local_hour
ORDER BY i.month, i.local_hour;

-- 6. Renewable potential by month: wind at wind sites, solar radiation at the solar site (archive, Dec 2025 – Nov 2026).
WITH hourly AS (
  SELECT
    i.month,
    i.local_hour,
    avgIf(w.wind_speed_ms, l.location_role = 'wind') AS wind_ms,
    avgIf(w.shortwave_radiation_wm2, l.location_role = 'solar') AS radiation_wm2
  FROM gold.fact_weather AS w
  JOIN gold.dim_interval AS i ON w.interval_key = i.interval_key
  JOIN gold.dim_location AS l ON w.location_key = l.location_key
  WHERE w.source_type = 'archive'
    AND i.local_date >= '2025-12-01'
    AND i.local_date <  '2026-12-01'
  GROUP BY i.month, i.local_hour
)
SELECT
  month,
  round(avg(wind_ms), 1) AS avg_wind_ms,
  round(avg(radiation_wm2)) AS avg_radiation_wm2,
  argMax(local_hour, radiation_wm2) AS sunniest_hour,
  round(max(radiation_wm2)) AS sunniest_hour_radiation_wm2,
  argMax(local_hour, wind_ms) AS windiest_hour
FROM hourly
GROUP BY month
ORDER BY month;