-- Cloud NL cost per 1,000 articles (Postgres). Same billing model as
-- sql/bigquery/04: per call, 3 features x ceil(chars / 1000) units, list
-- prices $1 (sentiment), $1 (entities), $2 (classification) per 1,000 units.
-- article_contents rows expire after 7 days (TTL), so this covers recent
-- articles only; BigQuery keeps the full history.

WITH calls AS (
  SELECT
    date_trunc('month', sa.analyzed_at)::date AS month,
    sa.article_id,
    greatest(1, ceil(coalesce(c.content_length, 1) / 1000.0))::int AS units
  FROM sentiment_analyses sa
  LEFT JOIN article_contents c ON c.article_id = sa.article_id
  WHERE sa.provider = 'GCP_NL'
)
SELECT
  month,
  count(DISTINCT article_id) AS articles,
  count(*) AS api_calls,
  round(count(*)::numeric / nullif(count(DISTINCT article_id), 0), 2) AS calls_per_article,
  sum(units) AS units_per_feature,
  round(sum(units) * (1.0 + 1.0 + 2.0) / 1000, 2) AS list_cost_usd,
  round(sum(units) * (1.0 + 1.0 + 2.0) / nullif(count(DISTINCT article_id), 0), 2)
    AS list_cost_per_1k_articles_usd
FROM calls
GROUP BY month
ORDER BY month DESC;
