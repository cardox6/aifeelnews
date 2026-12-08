-- Share of articles that failed or were not scored by the production model,
-- per day (BigQuery).
--
-- An article can fall out of the "good" path in three places:
--   1. the crawl fails (robots.txt, HTTP error, rate limit gave up)
--   2. the crawl works but Cloud NL fails, so the VADER fallback scores it
--   3. a score arrives but is missing or outside [-1, 1]
-- ingestion_events has one row per pipeline run; sentiment_events has one row
-- per scoring call. Together they give the funnel per day.

DECLARE days_back INT64 DEFAULT 90;

WITH runs AS (
  SELECT
    DATE(started_at) AS day,
    SUM(articles_fetched) AS fetched,
    SUM(articles_ingested) AS ingested,
    SUM(crawl_successful) AS crawl_ok,
    SUM(crawl_failed) AS crawl_failed
  FROM `aifeelnews.ingestion_events`
  WHERE started_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL days_back DAY)
  GROUP BY day
),
scores AS (
  SELECT
    DATE(ingested_at) AS day,
    COUNT(*) AS scored,
    COUNTIF(sentiment_provider = 'GCP_NL') AS scored_by_cloud_nl,
    COUNTIF(sentiment_provider != 'GCP_NL') AS scored_by_fallback,
    COUNTIF(sentiment_score IS NULL OR sentiment_score NOT BETWEEN -1 AND 1) AS bad_score
  FROM `aifeelnews.sentiment_events`
  WHERE ingested_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL days_back DAY)
  GROUP BY day
)
SELECT
  day,
  r.fetched,
  r.ingested,
  r.crawl_ok,
  r.crawl_failed,
  ROUND(SAFE_DIVIDE(r.crawl_failed, r.crawl_ok + r.crawl_failed), 3) AS crawl_failure_rate,
  s.scored,
  ROUND(SAFE_DIVIDE(s.scored_by_fallback, s.scored), 3) AS fallback_rate,
  ROUND(SAFE_DIVIDE(s.bad_score, s.scored), 4) AS bad_score_rate,
  -- Not a strict ratio (crawls lag ingestion by a few hours), but over a
  -- week it should sit near 1. A steady fall means a growing backlog.
  ROUND(SAFE_DIVIDE(s.scored_by_cloud_nl, r.ingested), 3) AS cloud_nl_coverage
FROM runs AS r
FULL OUTER JOIN scores AS s USING (day)
ORDER BY day DESC;
