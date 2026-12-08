-- Failed and unscored articles (Postgres). The operational database holds
-- the state directly, so this is one row of current totals instead of the
-- per-day funnel BigQuery reconstructs from events.

WITH latest_job AS (
  SELECT DISTINCT ON (article_id) article_id, status
  FROM crawl_jobs
  ORDER BY article_id, updated_at DESC NULLS LAST, id DESC
),
best_analysis AS (
  SELECT
    article_id,
    bool_or(provider = 'GCP_NL') AS has_cloud_nl,
    count(*) AS analyses
  FROM sentiment_analyses
  GROUP BY article_id
)
SELECT
  count(*) AS articles,
  count(*) FILTER (WHERE j.status = 'FAILED') AS crawl_failed,
  count(*) FILTER (WHERE j.status = 'FORBIDDEN_BY_ROBOTS') AS crawl_forbidden,
  count(*) FILTER (WHERE j.status IN ('PENDING', 'IN_PROGRESS', 'RATE_LIMITED')) AS crawl_waiting,
  count(*) FILTER (WHERE b.article_id IS NULL) AS no_analysis_record,
  count(*) FILTER (WHERE b.article_id IS NOT NULL AND NOT b.has_cloud_nl) AS fallback_only,
  count(*) FILTER (
    WHERE a.sentiment_score IS NULL OR a.sentiment_score NOT BETWEEN -1 AND 1
  ) AS bad_score,
  round(avg((b.article_id IS NULL OR NOT b.has_cloud_nl)::int)::numeric, 3)
    AS share_not_scored_by_cloud_nl,
  coalesce(sum(b.analyses), 0) AS analysis_rows  -- > articles means re-analysis
FROM articles a
LEFT JOIN latest_job j ON j.article_id = a.id
LEFT JOIN best_analysis b ON b.article_id = a.id;
