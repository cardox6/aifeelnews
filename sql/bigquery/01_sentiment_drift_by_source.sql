-- Sentiment drift per source, week by week (BigQuery).
--
-- Drift = the distribution of scores a source gets moves away from its own
-- history. That can be real news (a war starts) or a broken input (a site
-- redesign means the crawler now extracts cookie banners). Either way a human
-- should look. We compare each week's mean score with the same source's
-- previous 8 weeks and flag a z-score beyond ±3 when the week has at least
-- 30 articles (smaller weeks are too noisy to judge).
--
-- Cost: the table is partitioned by ingested_at, so the date filter limits
-- the bytes scanned. Run with: bq query --use_legacy_sql=false < this_file

DECLARE weeks_back INT64 DEFAULT 26;

WITH weekly AS (
  SELECT
    source_name,
    DATE_TRUNC(DATE(ingested_at), WEEK(MONDAY)) AS week,
    COUNT(*) AS n,
    AVG(sentiment_score) AS mean_score,
    COUNTIF(sentiment_label = 'positive') / COUNT(*) AS share_positive,
    COUNTIF(sentiment_label = 'neutral') / COUNT(*) AS share_neutral,
    COUNTIF(sentiment_label = 'negative') / COUNT(*) AS share_negative
  FROM `aifeelnews.sentiment_events`
  WHERE ingested_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL weeks_back * 7 DAY)
    AND sentiment_provider = 'GCP_NL'  -- don't mix models: VADER fallback has another scale
  GROUP BY source_name, week
),
with_baseline AS (
  SELECT
    *,
    AVG(mean_score) OVER w AS baseline_mean,
    STDDEV_SAMP(mean_score) OVER w AS baseline_sd,
    COUNT(*) OVER w AS baseline_weeks
  FROM weekly
  WINDOW w AS (PARTITION BY source_name ORDER BY week ROWS BETWEEN 8 PRECEDING AND 1 PRECEDING)
)
SELECT
  source_name,
  week,
  n,
  ROUND(mean_score, 3) AS mean_score,
  ROUND(baseline_mean, 3) AS baseline_mean,
  ROUND(SAFE_DIVIDE(mean_score - baseline_mean, baseline_sd), 2) AS z_score,
  ROUND(share_positive, 3) AS share_positive,
  ROUND(share_neutral, 3) AS share_neutral,
  ROUND(share_negative, 3) AS share_negative,
  n >= 30
    AND baseline_weeks >= 4
    AND ABS(SAFE_DIVIDE(mean_score - baseline_mean, baseline_sd)) > 3 AS drift_flag
FROM with_baseline
ORDER BY week DESC, ABS(SAFE_DIVIDE(mean_score - baseline_mean, baseline_sd)) DESC;
