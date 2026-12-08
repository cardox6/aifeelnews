# Quality and observability queries

Four questions an on-call engineer should be able to answer about this
pipeline in under a minute, each written twice: for **BigQuery**, where the
production event history lives, and for **Postgres**, so they run on
`make demo` with no cloud account. The SLOs built on them are in
[QUALITY_SLOS.md](QUALITY_SLOS.md).

| # | Question | BigQuery | Postgres |
|---|---|---|---|
| 1 | Is any source's sentiment drifting away from its own history? | [01](../sql/bigquery/01_sentiment_drift_by_source.sql) | [01](../sql/postgres/01_sentiment_drift_by_source.sql) |
| 2 | What share of articles failed or was not scored by the production model? | [02](../sql/bigquery/02_failed_and_unscored_share.sql) | [02](../sql/postgres/02_failed_and_unscored_share.sql) |
| 3 | How long from publication to a score, and how long since the last run? | [03](../sql/bigquery/03_ingestion_latency.sql) | [03](../sql/postgres/03_ingestion_latency.sql) |
| 4 | What does Cloud NL cost per 1,000 articles, and are we paying twice? | [04](../sql/bigquery/04_api_cost_per_1k_articles.sql) | [04](../sql/postgres/04_api_cost_per_1k_articles.sql) |

## Running them

```bash
# BigQuery (production dataset `aifeelnews`; read-only, a few MB scanned each)
bq query --use_legacy_sql=false < sql/bigquery/02_failed_and_unscored_share.sql

# Postgres (after `make demo`)
docker compose exec -T db psql -U postgres -d aifeelnews < sql/postgres/02_failed_and_unscored_share.sql
```

The BigQuery tables are partitioned by day (`ingested_at`, `started_at`), and
every query filters on the partition column. That keeps the bytes scanned,
and so the cost, proportional to the window you ask for, not to the table
size. Use `bq query --dry_run` to see the bytes before running one.

## Design notes

**Drift (1).** The query compares each source's weekly mean score with its
own previous 8 weeks, as a z-score. It flags only when the week has at
least 30 articles and the baseline has at least 4 weeks, because small
samples swing by chance. It keeps Cloud NL and VADER rows apart, since they
are different scales. Drift is not automatically a bug: it says "look
here". The [eval](EVAL_SENTIMENT.md) found that the model misreads event
words as sentiment about people, so a burst of war or disaster coverage can
move one source's mean with no change in the outlet's editorial line.

**Failed and unscored (2).** This is a funnel with three exits: crawl
failed, Cloud NL failed so the VADER fallback scored it, or the score was
missing or out of range. The new ingestion gate rejects out-of-range
scores, so a non-zero `bad_score_rate` in history marks rows written before
the gate.

**Latency vs freshness (3).** Latency is measured on articles that made
it. It cannot see a stopped pipeline, because a stopped pipeline writes no
rows. Freshness ("minutes since the last run") covers that case, and it is
what the existing `ingestion_stalled` alert watches. Use percentiles:
Mediastack sometimes returns days-old stories, and one of those would drag
a mean far from what most readers see.

**Cost (4).** `annotateText` bills each requested feature separately:
sentiment, entities and classification each cost one unit per started
1,000 characters. A 4,200-character article costs 5 units × 3 features. At
list price that is about **$20 per 1,000 articles** before the free tier
(verified on synthetic rows in the local database). The column to alert on
is `calls_per_article`. Before the re-analysis guard it reached about 6.6
in production, which means paying for the same article several times.

> Open question for the real data: `docs/COST_AND_SCALABILITY.md` budgets
> Cloud NL at $0–2 a month for about 4,500 calls. Three features × several
> units per call would exceed the 5,000-unit free tier. Query 4 on the
> production dataset settles which is right. Check the result against the
> billing export before the project is retired.

## Ingestion-time quality counters

Stored-data checks (above, and the `data_quality` block of `GET /metrics`)
tell you what is in the database. Ingestion-time checks tell you what was
rejected on the way in, which is no longer visible afterwards. Each run logs
one structured line:

```json
{"message": "ingestion_quality", "event": "ingestion_quality",
 "quality_received": 412, "quality_accepted": 377, "quality_duplicate_url": 21,
 "quality_empty_body": 9, "quality_text_repaired": 14, "quality_language_mismatch": 2,
 "quality_examples": {"empty_body": ["https://…"]}, "severity": "INFO", "...": "..."}
```

| Counter | Row kept? | Meaning |
|---|---|---|
| `empty_body` | dropped | title, description or URL empty after cleaning |
| `bad_published_at` | dropped | missing or unparseable date (the column is NOT NULL) |
| `duplicate_url` | dropped | same canonical URL twice in one batch |
| `over_length` | dropped | title or URL longer than the column |
| `text_repaired` | kept | entities or mojibake fixed by `clean_text` |
| `language_mismatch` | kept, flagged | stopwords disagree with the declared language |
| `duplicate_title` | kept, flagged | same title from the same source under another URL |
| `score_out_of_range` | VADER fallback | logged by the crawl worker as `quality_check=score_out_of_range` |

In Cloud Logging, a log-based metric on `jsonPayload.event="ingestion_quality"`
with a value extractor on, say, `jsonPayload.quality_empty_body` turns each
counter into a time series you can chart and alert on. The sketch is in
[QUALITY_SLOS.md](QUALITY_SLOS.md#alerting).
