"""Failure-mode helpers for the sentiment eval."""

from __future__ import annotations

from collections import Counter
from typing import Dict, Iterable, List, Sequence, Tuple

from evals.metrics import label_from_score, macro_f1


def error_types(y_true: Sequence[str], y_pred: Sequence[str]) -> Dict[str, int]:
    """Count each prediction as correct or as one of three kinds of mistake.

    polarity_flip     positive <-> negative: the costly error for users
    missed_sentiment  gold has a polarity, the model said neutral
    false_sentiment   gold is neutral, the model gave a polarity
    """
    out = {
        "correct": 0,
        "polarity_flip": 0,
        "missed_sentiment": 0,
        "false_sentiment": 0,
    }
    for t, p in zip(y_true, y_pred, strict=True):
        if t == p:
            out["correct"] += 1
        elif p == "neutral":
            out["missed_sentiment"] += 1
        elif t == "neutral":
            out["false_sentiment"] += 1
        else:
            out["polarity_flip"] += 1
    return out


def sentence_level_oracle(clusters: Sequence[str], y_true: Sequence[str]) -> List[str]:
    """Best possible output of a model that gives one label per sentence.

    For each sentence it predicts the most common gold label among its
    targets. Scoring this against gold gives the ceiling for any
    document-level model, however good, on target-level labels.
    """
    by_cluster: Dict[str, Counter] = {}
    for c, t in zip(clusters, y_true, strict=True):
        by_cluster.setdefault(c, Counter())[t] += 1
    majority = {c: counts.most_common(1)[0][0] for c, counts in by_cluster.items()}
    return [majority[c] for c in clusters]


def sweep_thresholds(
    scores: Sequence[float], y_true: Sequence[str], thresholds: Iterable[float]
) -> List[Tuple[float, float]]:
    """Macro F1 at each symmetric cut, for choosing a threshold on dev."""
    return [
        (t, macro_f1(y_true, [label_from_score(s, t) for s in scores]))
        for t in thresholds
    ]
