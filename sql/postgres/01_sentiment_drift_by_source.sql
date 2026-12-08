-- Sentiment drift per source, week by week (Postgres, runs on `make demo`).
-- Same logic as sql/bigquery/01: weekly mean vs the source's previous 8
-- weeks, flag |z| > 3 when the week has >= 30 articles. Uses the score on
-- articles (the label the feed shows), bucketed by published_at.
--   docker compose exec -T db psql -U postgres -d aifeelnews < sql/postgres/01_sentiment_drift_by_source.sql

WITH weekly AS (
  SELECT
    s.name AS source_name,
    date_trunc('week', a.published_at)::date AS week,
    count(*) AS n,
    avg(a.sentiment_score) AS mean_score,
    avg((a.sentiment_label = 'positive')::int) AS share_positive,
    avg((a.sentiment_label = 'neutral')::int) AS share_neutral,
    avg((a.sentiment_label = 'negative')::int) AS share_negative
  FROM articles a
  JOIN sources s ON s.id = a.source_id
  WHERE a.published_at >= now() - interval '26 weeks'
  GROUP BY s.name, week
),
with_baseline AS (
  SELECT
    *,
    avg(mean_score) OVER w AS baseline_mean,
    stddev_samp(mean_score) OVER w AS baseline_sd,
    count(*) OVER w AS baseline_weeks
  FROM weekly
  WINDOW w AS (PARTITION BY source_name ORDER BY week ROWS BETWEEN 8 PRECEDING AND 1 PRECEDING)
)
SELECT
  source_name,
  week,
  n,
  round(mean_score::numeric, 3) AS mean_score,
  round(baseline_mean::numeric, 3) AS baseline_mean,
  round(((mean_score - baseline_mean) / nullif(baseline_sd, 0))::numeric, 2) AS z_score,
  round(share_positive::numeric, 3) AS share_positive,
  round(share_neutral::numeric, 3) AS share_neutral,
  round(share_negative::numeric, 3) AS share_negative,
  coalesce(
    n >= 30 AND baseline_weeks >= 4
      AND abs((mean_score - baseline_mean) / nullif(baseline_sd, 0)) > 3,
    false
  ) AS drift_flag
FROM with_baseline
ORDER BY week DESC, source_name;
