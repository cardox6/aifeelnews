"""Score NewsMTSC with the sentiment code the app ships.

Usage (from the repo root):

    python -m evals.run_eval download                       # fetch + verify data
    python -m evals.run_eval score --provider vader         # free, local
    python -m evals.run_eval score --provider gcp_nl --dry-run   # cost estimate only
    python -m evals.run_eval score --provider gcp_nl --yes  # calls Cloud NL
    python -m evals.run_eval report                         # metrics + markdown

Scores, not labels, are saved, so the threshold can be studied afterwards
without paying for a second run. Each sentence is scored once and reused for
every target in it, which is also exactly what a document-level model does in
production: it cannot tell targets apart.
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from evals.newsmtsc import Example, download, load_split

RESULTS = Path(__file__).resolve().parent / "results"
Scorer = Callable[[str], Tuple[float, Optional[float]]]
FIELDS = ["id", "cluster", "y_true", "score", "magnitude"]


def estimate_units(examples: Sequence[Example]) -> int:
    """Cloud NL billing units: one per started 1,000 characters, per request."""
    unique = {e.cluster: e.sentence for e in examples}
    return sum(max(1, math.ceil(len(s) / 1000)) for s in unique.values())


CACHE_FIELDS = ["cluster", "score", "magnitude"]


def _cache_path(out: Path) -> Path:
    return out.parent / "cache" / out.name


def _load_scores(path: Path) -> Dict[str, Tuple[str, str]]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {r["cluster"]: (r["score"], r["magnitude"]) for r in csv.DictReader(f)}


def score_split(examples: Sequence[Example], scorer: Scorer, out: Path) -> None:
    """Score each unique sentence once and write one row per target to ``out``.

    Every new score is appended to a per-sentence cache (``results/cache/``)
    and flushed before the next API call. A run that crashes halfway (quota,
    network, Ctrl-C) therefore keeps what it paid for, and a rerun, with or
    without ``--limit``, only scores sentences missing from the cache. The
    sentence text is never written.
    """
    cache = _cache_path(out)
    cache.parent.mkdir(parents=True, exist_ok=True)
    # Earlier runs (before the cache existed) are reused too.
    done = {**_load_scores(out), **_load_scores(cache)}
    new_file = not cache.exists()
    with cache.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CACHE_FIELDS, lineterminator="\n")
        if new_file:
            writer.writeheader()
        for i, e in enumerate(examples, start=1):
            if e.cluster in done:
                continue
            score, magnitude = scorer(e.sentence)
            done[e.cluster] = (
                repr(score),
                "" if magnitude is None else repr(magnitude),
            )
            writer.writerow(
                {
                    "cluster": e.cluster,
                    "score": done[e.cluster][0],
                    "magnitude": done[e.cluster][1],
                }
            )
            f.flush()
            if i % 100 == 0:
                print(f"  scored {i}/{len(examples)}")

    rows = [
        {
            "id": e.id,
            "cluster": e.cluster,
            "y_true": e.label,
            "score": done[e.cluster][0],
            "magnitude": done[e.cluster][1],
        }
        for e in examples
    ]
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def vader_scorer() -> Scorer:
    """The app's own VADER path (app/utils/sentiment.py)."""
    from app.utils.sentiment import analyze_sentiment_vader

    def score(text: str) -> Tuple[float, Optional[float]]:
        return analyze_sentiment_vader(text)[1], None

    return score


def gcp_nl_scorer() -> Scorer:
    """The app's own Cloud NL client (app/utils/gcp_nlp.py), analyzeSentiment.

    Production called annotateText, which returns the same document sentiment
    but also bills entity and classification units. analyzeSentiment bills one
    sentiment unit only, so the eval costs a third as much for the same score.
    """
    from app.utils.gcp_nlp import GcpNlpClient

    client = GcpNlpClient()

    def score(text: str) -> Tuple[float, Optional[float]]:
        _, s, m = client.analyze_sentiment(text, language="en")
        # The app client swallows every API error (quota, auth, timeout) and
        # returns ("neutral", 0.0, None) so the pipeline keeps running. A real
        # response always carries a magnitude, so None means "no answer":
        # stop instead of caching a fake 0.0 for the rest of the run.
        if m is None:
            raise RuntimeError(
                "Cloud NL returned no magnitude, so the call failed (check the "
                "log above for quota or credentials). Scores so far are cached."
            )
        return s, m

    return score


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("download")
    s = sub.add_parser("score")
    s.add_argument("--provider", choices=["vader", "gcp_nl"], required=True)
    s.add_argument("--split", choices=["dev", "test", "both"], default="both")
    s.add_argument("--limit", type=int, help="score only the first N rows")
    s.add_argument("--dry-run", action="store_true", help="print the cost estimate")
    s.add_argument("--yes", action="store_true", help="confirm paid API calls")
    sub.add_parser("report")
    args = p.parse_args(argv)

    if args.cmd == "download":
        download()
        return 0
    if args.cmd == "report":
        from evals.report import main as report_main

        return report_main()

    splits = ["dev", "test"] if args.split == "both" else [args.split]
    data = {
        sp: load_split(sp)[: args.limit] if args.limit else load_split(sp)
        for sp in splits
    }
    units = sum(estimate_units(ex) for ex in data.values())
    print(
        f"{sum(len(x) for x in data.values())} rows, {units} Cloud NL units if uncached."
    )
    if args.provider == "gcp_nl":
        print(
            "Sentiment analysis: first 5,000 units/month free, then $1 per 1,000 "
            f"units -> worst case ${max(0, units - 5000) / 1000:.2f} beyond the free "
            "tier (check this month's usage first)."
        )
        if args.dry_run or not args.yes:
            print("No API calls made. Re-run with --yes to score.")
            return 0
    elif args.dry_run:
        return 0

    scorer = vader_scorer() if args.provider == "vader" else gcp_nl_scorer()
    for sp, examples in data.items():
        out = RESULTS / f"{args.provider}_{sp}.csv"
        print(f"Scoring {sp} -> {out.relative_to(RESULTS.parent.parent)}")
        score_split(examples, scorer, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
