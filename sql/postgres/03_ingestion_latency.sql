-- Publish-to-score latency and crawl queue wait (Postgres).
-- analyzed_at is when the authoritative score was written; crawl_jobs
-- records how long a job waited in the queue before it was fetched.

WITH scored AS (
  SELECT
    date_trunc('day', sa.analyzed_at)::date AS day,
    extract(epoch FROM sa.analyzed_at - a.published_at) / 60 AS minutes
  FROM sentiment_analyses sa
  JOIN articles a ON a.id = sa.article_id
  WHERE sa.analyzed_at >= now() - interval '30 days'
    AND sa.analyzed_at >= a.published_at
),
queue AS (
  SELECT
    date_trunc('day', created_at)::date AS day,
    extract(epoch FROM fetched_at - created_at) / 60 AS minutes
  FROM crawl_jobs
  WHERE created_at >= now() - interval '30 days' AND fetched_at IS NOT NULL
)
SELECT
  day,
  count(s.minutes) AS scored,
  round(percentile_cont(0.5) WITHIN GROUP (ORDER BY s.minutes)::numeric, 1) AS publish_to_score_p50_min,
  round(percentile_cont(0.9) WITHIN GROUP (ORDER BY s.minutes)::numeric, 1) AS publish_to_score_p90_min,
  (SELECT round(percentile_cont(0.9) WITHIN GROUP (ORDER BY q.minutes)::numeric, 1)
     FROM queue q WHERE q.day = s.day) AS crawl_queue_wait_p90_min
FROM scored s
GROUP BY day
ORDER BY day DESC;
