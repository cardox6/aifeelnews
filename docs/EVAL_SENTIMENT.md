# Sentiment eval: the model I shipped vs. what my thesis found

aiFeelNews puts a sentiment label on every article. Production used Google
Cloud Natural Language (Cloud NL) document sentiment with a ±0.25 cut, and
the demo and fallback path uses VADER with a ±0.05 cut. Neither was ever
measured against labelled data while the app was live. This document
measures them on the same benchmark and split as my bachelor thesis
(`bt-news-sentiment-eval`), so the two projects can be compared directly.

Code: [`evals/`](../evals/README.md). Generated numbers:
[`evals/results/REPORT.md`](../evals/results/REPORT.md).

## Setup

| | |
|---|---|
| Benchmark | NewsMTSC `rw` (Hamborg & Donnay, 2021, MIT). The author's own test split: **803 labelled targets in 747 sentences** from political news |
| Label | How the sentence treats one named person: negative / neutral / positive |
| Models | The app's own code paths: `analyze_sentiment_vader` and `GcpNlpClient.analyze_sentiment` |
| Thresholds | Production cuts (VADER ±0.05, Cloud NL ±0.25), plus a cut tuned on the 343-row dev split and then applied once to test |
| Headline metric | **Macro F1** with a 95% sentence-cluster bootstrap CI (B = 10,000, seed 42), and Cohen's κ |

**Why macro F1.** It averages the F1 of the three classes with equal weight.
Accuracy would reward a model that mostly says "neutral", the largest
class. Macro F1 makes it pay for missing the rarer positive class.

**Why a cluster bootstrap.** Some sentences have several labelled targets.
Those rows are not independent, so the bootstrap resamples whole sentences.
Resampling rows would give intervals that look tighter than the evidence
supports.

**Why tune on dev, report on test.** If you choose a threshold by looking at
the test set, the test score stops being an unbiased estimate. The dev split
exists to make that choice.

## Results (test split, n = 803)

| Model | Cut | Macro F1 [95% CI] | κ |
|---|---:|---|---:|
| **Cloud NL (production)** | ±0.25 | *pending your run, see below* | |
| VADER, the app's demo/fallback path | ±0.05 | **0.513** [0.478–0.549] | 0.277 |
| VADER, cut tuned on dev | ±0.30 | 0.530 [0.494–0.566] | 0.295 |
| *Majority-label oracle: best one-label-per-sentence output* | – | ≈ 0.974 | – |
| Thesis: fine-tuned RoBERTa-base | – | 0.837 [0.809–0.862] | 0.758 |
| Thesis: GPT-5.6 Terra, 5-shot | – | 0.821 [0.794–0.848] | 0.726 |
| Thesis: Claude Sonnet 5, 0-shot | – | 0.790 [0.759–0.820] | 0.687 |
| Thesis: VADER, sentence-level | – | 0.513 [0.477–0.549] | 0.277 |

**The pipeline reproduces the thesis exactly.** The app's VADER path gives
the same prediction as the thesis VADER run on **803 of 803** rows. That
checks the loader, the label mapping and the metrics before any new number
is trusted. The lower CI bound differs in the third decimal because a
different random-number generator draws the resamples.

**Tuning VADER's cut does not help.** The best dev cut (±0.30) adds 1.7
points, but the CIs overlap almost entirely. The lexicon is the limit, not
the threshold.

## Failure modes (VADER at ±0.05)

Confusion matrix (rows are gold, columns are predictions):

| | negative | neutral | positive |
|---|---:|---:|---:|
| **negative** | 159 | 62 | 74 |
| **neutral** | 82 | 142 | 95 |
| **positive** | 44 | 32 | 113 |

1. **False sentiment is the biggest error (177 of 389 mistakes).** VADER
   gives a polarity to neutral reporting: it calls only 29% of rows
   neutral, while 40% of the gold labels are neutral. Sentiment words about
   the *event* ("attack", "win", "crisis") get read as sentiment about the
   *person*.
2. **Polarity flips: 118 rows, 15% of the set.** For a product that ranks
   sources by mood, this is the expensive error. Example ids are in
   `evals/results/vader_test.csv`.
3. **Reported speech is harder.** On sentences that contain a quotation,
   macro F1 drops to 0.457, against 0.538 on sentences without one. Whose
   sentiment is it, the speaker's or the subject's?
4. **Sentences with mixed targets fail badly but are rare.** In 48 rows the
   same sentence treats two people differently. VADER gets 35% of those
   right, because one score per sentence cannot be right for both.

**What surprised me.** I expected the gap between document-level and
target-level sentiment to explain most of the error. It doesn't. A perfect
model that outputs one label per sentence (each sentence's majority gold
label) still reaches macro F1 ≈ 0.974 on this test set, because
mixed-target sentences are rare. Almost all of the 0.46 gap to that oracle comes from the lexicon misreading news
language, not from the task framing. In production the framing matters
more, because Cloud NL scored a whole article body, often with many people
in it, while NewsMTSC labels single sentences.

## The production label vs. the provisional label

Ingestion writes a free VADER label from the title and description at once.
The crawl worker later overwrites it with the Cloud NL result. The bundled
seed keeps the final Cloud NL labels of 50 English production articles, so
the two can be compared at no cost:

| Cloud NL (stored) \ VADER (provisional) | negative | neutral | positive |
|---|---:|---:|---:|
| **negative** | 14 | 1 | 2 |
| **neutral** | 13 | 1 | 17 |
| **positive** | 0 | 1 | 1 |

They agree on only **32%** of articles (κ = 0.11, barely above chance). Until
an article was crawled, the feed showed a label that was close to noise.
This is not ground truth, and the two models also see different inputs.
Still, it is a quality gap that no metric was watching. The stored Cloud NL
labels are also 62% neutral, which matches the 53% neutral on the hosted
dashboard. That points to the ±0.25 cut.

## Cloud NL run (pending)

The production model needs a paid API, so it is a step for you to run (see
[`evals/README.md`](../evals/README.md)). Dev + test is **1,067 units**,
well inside the 5,000 free sentiment units per month. **Run it before
the retirement runbook disables the API.**

Predictions written down before the run, so the result can confirm or
refute them:

- Cloud NL will beat VADER clearly but stay below fine-tuned RoBERTa.
- At ±0.25 its main error will be *missed sentiment* (too much neutral),
  the opposite of VADER. The dev sweep should prefer a lower cut.
- Polarity flips will be much rarer than VADER's 15%.

## Limits

- **English only.** NewsMTSC has no German. A third of the seed (25 of 75 articles) is German
  and remains unmeasured.
- **Domain shift.** NewsMTSC is US political news. The app's feeds also
  cover business, sport and science.
- **Sentence vs. article.** Production scored full article bodies, so these
  numbers describe the model, not the exact production inputs.

## What I would do at production scale

- Keep a small, versioned golden set from our own feeds, labelled at
  article level in EN and DE, and run this eval in CI on every change to
  the model, the threshold or the text extraction. Fail the build if macro
  F1 drops by more than the CI half-width.
- Store the raw score and the model version with every label, so a new
  threshold can be backfilled without calling the API again. The app
  already stores the score.
- Don't show a provisional label as if it were final. Mark it as pending,
  or wait for the authoritative score.
- For target-level questions ("how is person X covered?"), use a
  target-dependent model. The thesis shows that fine-tuned RoBERTa is about
  32 points of macro F1 better than the lexicon, and it runs on our own
  hardware with no per-call fee.
