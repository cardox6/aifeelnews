-- Cloud NL API cost per 1,000 articles, per month (BigQuery).
--
-- Billing model (https://cloud.google.com/natural-language/pricing, checked
-- 2026-12): one unit per started 1,000 characters, per feature, per call.
-- The crawl worker calls annotateText with three features (sentiment,
-- entities, classification), so each call bills three times. Free tiers
-- are monthly per feature; list prices are below and are easy to update.
--
-- The calls_per_article column is the one to watch: it should be 1.0. Before
-- the re-analysis guard, retried crawl jobs re-called the API and it reached
-- about 6.6 in production, a cost bug that this query makes visible.

DECLARE months_back INT64 DEFAULT 12;
DECLARE usd_per_1k_sentiment FLOAT64 DEFAULT 1.0;
DECLARE usd_per_1k_entity FLOAT64 DEFAULT 1.0;
DECLARE usd_per_1k_classify FLOAT64 DEFAULT 2.0;
DECLARE free_sentiment INT64 DEFAULT 5000;
DECLARE free_entity INT64 DEFAULT 5000;
DECLARE free_classify INT64 DEFAULT 30000;

WITH calls AS (
  SELECT
    DATE_TRUNC(DATE(ingested_at), MONTH) AS month,
    article_id,
    -- content_length is the extracted text sent to the API, in characters.
    GREATEST(1, CAST(CEIL(IFNULL(content_length, 1) / 1000) AS INT64)) AS units
  FROM `aifeelnews.sentiment_events`
  WHERE ingested_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL months_back * 31 DAY)
    AND sentiment_provider = 'GCP_NL'
),
monthly AS (
  SELECT
    month,
    COUNT(*) AS api_calls,
    COUNT(DISTINCT article_id) AS articles,
    SUM(units) AS units_per_feature
  FROM calls
  GROUP BY month
)
SELECT
  month,
  articles,
  api_calls,
  ROUND(api_calls / articles, 2) AS calls_per_article,
  units_per_feature,
  -- What it would cost without free tiers: the number that scales.
  ROUND(units_per_feature * (usd_per_1k_sentiment + usd_per_1k_entity + usd_per_1k_classify) / 1000, 2)
    AS list_cost_usd,
  ROUND(1000 * units_per_feature * (usd_per_1k_sentiment + usd_per_1k_entity + usd_per_1k_classify)
    / 1000 / articles, 2) AS list_cost_per_1k_articles_usd,
  -- What was actually billed after the monthly free tiers.
  ROUND(
    (GREATEST(units_per_feature - free_sentiment, 0) * usd_per_1k_sentiment
     + GREATEST(units_per_feature - free_entity, 0) * usd_per_1k_entity
     + GREATEST(units_per_feature - free_classify, 0) * usd_per_1k_classify) / 1000, 2
  ) AS billed_cost_usd
FROM monthly
ORDER BY month DESC;
