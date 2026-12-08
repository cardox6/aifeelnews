"""Tests for the offline sentiment-eval metrics (evals/metrics.py).

Expected values are worked out by hand in the comments, so a reader can check
the arithmetic without trusting scikit-learn (which the app does not depend on).
"""

import pytest

from evals.metrics import (
    LABELS,
    bootstrap_ci,
    cohen_kappa,
    confusion_matrix,
    label_from_score,
    macro_f1,
    per_class,
)


def test_confusion_matrix_counts_rows_as_gold_and_columns_as_predicted() -> None:
    y_true = ["negative", "negative", "neutral", "positive"]
    y_pred = ["negative", "neutral", "neutral", "negative"]
    cm = confusion_matrix(y_true, y_pred)
    assert LABELS == ("negative", "neutral", "positive")
    assert cm == [
        [1, 1, 0],  # gold negative: 1 right, 1 called neutral
        [0, 1, 0],  # gold neutral
        [1, 0, 0],  # gold positive: called negative (a polarity flip)
    ]


def test_per_class_precision_recall_f1() -> None:
    y_true = ["negative", "negative", "neutral", "positive"]
    y_pred = ["negative", "neutral", "neutral", "negative"]
    stats = per_class(y_true, y_pred)
    # negative: TP=1, FP=1 (the positive), FN=1 -> P=0.5 R=0.5 F1=0.5
    assert stats["negative"] == pytest.approx(
        {"precision": 0.5, "recall": 0.5, "f1": 0.5, "support": 2}
    )
    # positive: never predicted -> P=0 (no division error), R=0, F1=0
    assert stats["positive"]["f1"] == 0.0


def test_macro_f1_averages_classes_equally() -> None:
    y_true = ["negative", "negative", "neutral", "positive"]
    y_pred = ["negative", "neutral", "neutral", "negative"]
    # neutral: TP=1, FP=1, FN=0 -> P=0.5 R=1 F1=2/3
    # macro = (0.5 + 2/3 + 0) / 3
    assert macro_f1(y_true, y_pred) == pytest.approx((0.5 + 2 / 3 + 0) / 3)


def test_macro_f1_is_one_for_perfect_predictions() -> None:
    y = ["negative", "neutral", "positive", "neutral"]
    assert macro_f1(y, y) == 1.0


def test_cohen_kappa_corrects_for_chance_agreement() -> None:
    # Observed agreement 0.5; both raters say each class half the time on a
    # two-class set, so chance agreement 0.5 -> kappa 0.
    y_true = ["negative", "negative", "positive", "positive"]
    y_pred = ["negative", "positive", "negative", "positive"]
    assert cohen_kappa(y_true, y_pred) == pytest.approx(0.0)
    assert cohen_kappa(y_true, y_true) == pytest.approx(1.0)


def test_label_from_score_uses_inclusive_symmetric_cuts() -> None:
    assert label_from_score(0.25, 0.25) == "positive"
    assert label_from_score(-0.25, 0.25) == "negative"
    assert label_from_score(0.249, 0.25) == "neutral"
    assert label_from_score(0.0, 0.0) == "positive"  # zero cut: ties go positive


def test_bootstrap_ci_resamples_whole_clusters() -> None:
    # Two clusters: one fully right, one fully wrong. Every resample draws two
    # clusters, so accuracy can only be 0, 0.5 or 1, and the interval must
    # bracket the point estimate.
    y_true = ["positive", "positive", "negative", "negative"]
    y_pred = ["positive", "positive", "positive", "positive"]
    clusters = ["a", "a", "b", "b"]

    def accuracy(t: list[str], p: list[str]) -> float:
        return sum(x == y for x, y in zip(t, p)) / len(t)

    low, high = bootstrap_ci(y_true, y_pred, clusters, accuracy, n_boot=500, seed=1)
    assert low == 0.0
    assert high == 1.0
    again = bootstrap_ci(y_true, y_pred, clusters, accuracy, n_boot=500, seed=1)
    assert again == (low, high)  # seeded, so reproducible
