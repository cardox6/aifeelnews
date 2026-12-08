# Offline sentiment eval

Scores the sentiment code the app ships against NewsMTSC, a labelled set of
news sentences (Hamborg & Donnay, 2021, MIT license). The write-up is in
[docs/EVAL_SENTIMENT.md](../docs/EVAL_SENTIMENT.md). The generated numbers
are in [results/REPORT.md](results/REPORT.md).

```bash
pip install -r requirements.txt
export ENV=test DATABASE_URL=sqlite:///eval.db   # the app config needs one; nothing is written

python -m evals.run_eval download                  # fetch + sha256-verify dev/test into evals/data/
python -m evals.run_eval score --provider vader    # free, ~5 s
python -m evals.run_eval report                    # results/metrics.json + results/REPORT.md
```

## Cloud NL (the production model)

This calls a paid API, so it is opt-in. The scorer uses the app's own
`GcpNlpClient.analyze_sentiment`, which bills **one sentiment unit per sentence**.
Production called `annotateText`, which returns the same document sentiment
but also bills entity and classification units.

```bash
gcloud auth application-default login             # or GOOGLE_APPLICATION_CREDENTIALS=...
export GOOGLE_CLOUD_PROJECT=<project-id>
python -m evals.run_eval score --provider gcp_nl --dry-run           # prints units, makes no calls
python -m evals.run_eval score --provider gcp_nl --split dev --limit 20 --yes   # smoke test, 20 units
python -m evals.run_eval score --provider gcp_nl --yes               # 1,067 units for dev + test
python -m evals.run_eval report
```

The first 5,000 sentiment units each month are free
([pricing](https://cloud.google.com/natural-language/pricing)). Check the
billing console for this month's usage before running. A run that stops
halfway keeps every score it got (in `results/cache/`, flushed after each call) and a rerun only bills the sentences still missing. If a call fails, the script stops instead of saving a fake score.

## What gets committed

`results/*.csv` hold ids, gold labels and scores. They never hold the
sentence text, and a test enforces that. The dataset files in `evals/data/`
are gitignored.
