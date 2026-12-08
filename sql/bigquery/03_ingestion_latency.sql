-- Ingestion latency and freshness (BigQuery).
--
-- Two different questions:
--   * Latency: how long from a story's publication to a score on the site?
--     (sentiment_events.ingested_at is written when the score is produced.)
--   * Freshness: how long since the pipeline last finished a run? This is
--     the number that catches a stopped scheduler, which latency can't,
--     because a stopped pipeline produces no rows to measure.
-- Percentiles, not averages: one article published days ago and picked up
-- late would drag a mean far from what most readers experience.

DECLARE days_back INT64 DEFAULT 30;

WITH latency AS (
  SELECT
    DATE(ingested_at) AS day,
    COUNT(*) AS n,
    APPROX_QUANTILES(TIMESTAMP_DIFF(ingested_at, published_at, MINUTE), 100) AS q
  FROM `aifeelnews.sentiment_events`
  WHERE ingested_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL days_back DAY)
    AND published_at IS NOT NULL
    AND published_at <= ingested_at  -- skip clock-skewed future dates
  GROUP BY day
),
runs AS (
  SELECT
    DATE(started_at) AS day,
    COUNT(*) AS runs,
    APPROX_QUANTILES(duration_seconds, 100)[OFFSET(95)] AS run_p95_seconds
  FROM `aifeelnews.ingestion_events`
  WHERE started_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL days_back DAY)
  GROUP BY day
)
SELECT
  day,
  l.n,
  l.q[OFFSET(50)] AS publish_to_score_p50_min,
  l.q[OFFSET(90)] AS publish_to_score_p90_min,
  l.q[OFFSET(99)] AS publish_to_score_p99_min,
  r.runs,
  ROUND(r.run_p95_seconds, 1) AS run_p95_seconds,
  (
    SELECT TIMESTAMP_DIFF(CURRENT_TIMESTAMP(), MAX(finished_at), MINUTE)
    FROM `aifeelnews.ingestion_events`
    WHERE started_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 7 DAY)
  ) AS minutes_since_last_run
FROM latency AS l
FULL OUTER JOIN runs AS r USING (day)
ORDER BY day DESC;
