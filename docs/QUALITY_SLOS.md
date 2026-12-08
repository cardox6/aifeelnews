# Proposed SLIs, SLOs and alerts for the pipeline

A proposal on paper. The hosted app is being retired, so none of this is
deployed, and no new infrastructure was added to write it. It shows how I
would run the pipeline if it were a product.

**Vocabulary.**
An **SLI** (service level indicator) is a measured ratio of good events to
valid events, such as "articles scored by Cloud NL ÷ articles ingested".
An **SLO** (objective) is the target for that ratio over a window, such as
"≥ 95% over 28 days". The **error budget** is what the SLO allows to go
wrong: at 95% over 28 days, 5% of articles may miss. While budget remains,
you ship. When it is burning fast, you stop and fix.

The SLOs are chosen from the user's point of view: *is the feed current,
is every article scored, can I trust the score, and does it cost what we
planned?* Server metrics like CPU are not on the list on purpose.

## The SLOs

| # | User question | SLI (good ÷ valid) | SLO (28-day window) | Data source |
|---|---|---|---|---|
| 1 | Is the feed current? | 5-minute intervals where the last completed run is < 9 h old ÷ all intervals | **99%** | `ingestion_runs` log metric (exists); query 3 |
| 2 | Is every article scored by the production model? | articles with a Cloud NL score within 24 h ÷ articles ingested | **95%** | query 2 (`cloud_nl_coverage`, `fallback_rate`) |
| 3 | How stale is a new story? | articles scored within 12 h of publication ÷ articles scored | **90%** | query 3 (p90 latency) |
| 4 | Can I trust the stored data? | rows that pass the validity checks ÷ rows written | **99.9%** | `ingestion_quality` log line, `/metrics` `data_quality` |
| 5 | Is the model still as good as we measured? | golden-set macro F1 ≥ baseline − CI half-width, on every model, threshold or extraction change | **every release** | `evals/` in CI |
| 6 | Are we paying once per article? | Cloud NL calls ÷ distinct articles | **≤ 1.05** per month | query 4 (`calls_per_article`) |
| – | Is the API up? | successful uptime checks ÷ checks | 99.5% | uptime check (exists) |

Why these numbers:

- **1 (freshness):** the scheduler runs every 8 hours (`0 */8 * * *`), so 9
  hours leaves one hour for retries and log lag. The existing
  `ingestion_stalled` alert already uses that 9-hour threshold. This turns
  it into a measured objective.
- **2 (coverage):** a free-tier pipeline can lose some articles to
  `robots.txt` blocks and paywalls. Those count as valid misses. At the
  ~75 articles a day in `COST_AND_SCALABILITY.md`, 95% allows about 4
  misses a day, or roughly 100 over the 28-day window.
- **4 (validity) is a gate, not a budget.** An out-of-range score must
  never reach the feed. The crawl worker now rejects it, so the SLO tracks
  how often the gate fires, not whether bad data is tolerated.
- **5 (model quality)** can't be measured live, because production has no
  labels. It is enforced at change time instead (an offline eval in CI),
  and watched in production by proxy: the drift query and the label mix.
  The eval showed why the proxy matters: Cloud NL's ±0.25 cut kept 62% of
  the seed articles neutral.

## Alerting

Alert on **symptoms users feel**, and on **budget burn**, not on every
blip.

| Alert | Condition | Severity | Why this shape |
|---|---|---|---|
| Ingestion stalled | no `ingestion_runs` metric for 9 h | page | absence alert: a stopped pipeline emits nothing (**exists**) |
| Coverage burning | fallback + unscored rate > 5× the budget rate over 6 h, **and** > 5× over 30 min | page | multi-window burn rate: the long window proves it's real, the short one that it's still happening |
| Coverage slow burn | > 2× budget rate over 3 days | ticket | catches a slow leak that never trips the fast alert |
| Validity gate fired | any `quality_check=score_out_of_range`, or `quality_empty_body` > 20% of `quality_received` in a run | ticket | a feed changed shape: look today, no need to wake anyone |
| Drift | query 1 flags ≥ 2 sources in the same week | ticket | it may be news, not a bug; a human decides |
| Cost | `calls_per_article` > 1.05, or a budget alert at 50/90/100% of the monthly cap | ticket / page at 100% | the 6.6× re-analysis bug would have tripped this in a day |

How each would be built (left unbuilt here):

- **Log-based metrics** for the `ingestion_quality` counters: a
  `google_logging_metric` with filter `jsonPayload.event="ingestion_quality"`
  and a `value_extractor` such as `EXTRACT(jsonPayload.quality_empty_body)`,
  the same pattern as the four log metrics already in `infra/main.tf`.
- **Scheduled queries** for SLOs 2, 3 and 6: run queries 2–4 daily into a
  small `slo_daily` table, and point an alert at it through a log line or a
  custom metric. BigQuery scheduled queries cost only the bytes scanned:
  a few MB a day here.
- **A Cloud Billing budget** with email thresholds: free, and the most
  direct cost guardrail there is.
- **Burn-rate alerts** use Cloud Monitoring's SLO feature, once the SLIs
  exist as time series.

## What I'd add next at scale

- A dead-letter table for dropped rows, so "why was this article rejected"
  can be answered per article, not only per count.
- The model version and threshold in every `sentiment_events` row (the
  `sentiment_model` column exists), so a threshold change shows up as a step
  in the drift chart instead of looking like the world changed.
- A small labelled sample from our own feeds each month (EN + DE), so the
  live macro F1 is measured, not inferred from a benchmark.
