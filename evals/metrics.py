"""Classification metrics for the offline sentiment eval, in plain Python.

Written out by hand instead of importing scikit-learn, so the app keeps its
dependency list and each formula is readable next to its docstring.

Conventions
-----------
Labels are the strings the app already stores: ``negative``, ``neutral``,
``positive``. A confusion matrix has gold labels as rows and predictions as
columns, in ``LABELS`` order.
"""

from __future__ import annotations

import random
from collections import Counter
from typing import Callable, Dict, List, Sequence, Tuple

LABELS: Tuple[str, str, str] = ("negative", "neutral", "positive")


def label_from_score(score: float, threshold: float) -> str:
    """Map a score in [-1, 1] to a label with symmetric, inclusive cuts.

    Same rule as ``GcpNlpClient`` and the VADER helper in the app:
    ``score >= t`` is positive, ``score <= -t`` is negative, else neutral.
    """
    if score >= threshold:
        return "positive"
    if score <= -threshold:
        return "negative"
    return "neutral"


def confusion_matrix(y_true: Sequence[str], y_pred: Sequence[str]) -> List[List[int]]:
    index = {label: i for i, label in enumerate(LABELS)}
    cm = [[0] * len(LABELS) for _ in LABELS]
    for t, p in zip(y_true, y_pred, strict=True):
        cm[index[t]][index[p]] += 1
    return cm


def per_class(y_true: Sequence[str], y_pred: Sequence[str]) -> Dict[str, Dict]:
    """Precision, recall, F1 and support for each label.

    precision = TP / (TP + FP): of the items we called X, how many were X.
    recall    = TP / (TP + FN): of the items that were X, how many we found.
    F1 is their harmonic mean. A class never predicted gets precision 0
    instead of a division error.
    """
    cm = confusion_matrix(y_true, y_pred)
    out: Dict[str, Dict] = {}
    for i, label in enumerate(LABELS):
        tp = cm[i][i]
        fp = sum(cm[r][i] for r in range(len(LABELS))) - tp
        fn = sum(cm[i]) - tp
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = (
            2 * precision * recall / (precision + recall) if precision + recall else 0.0
        )
        out[label] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": sum(cm[i]),
        }
    return out


def macro_f1(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    """Unweighted mean of the per-class F1 scores.

    Each class counts the same, however rare. On NewsMTSC that stops a model
    from scoring well just by calling most sentences neutral. This is the
    F1m that Hamborg & Donnay (2021) and the thesis report.
    """
    stats = per_class(y_true, y_pred)
    return float(sum(s["f1"] for s in stats.values())) / len(LABELS)


def accuracy(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    return sum(t == p for t, p in zip(y_true, y_pred, strict=True)) / len(y_true)


def cohen_kappa(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    """Agreement corrected for chance: (p_o - p_e) / (1 - p_e).

    p_o is observed agreement; p_e is the agreement two raters would reach by
    labelling at random with their own label frequencies. 0 means no better
    than chance, 1 means perfect agreement.
    """
    n = len(y_true)
    p_o = accuracy(y_true, y_pred)
    true_counts, pred_counts = Counter(y_true), Counter(y_pred)
    p_e = sum(true_counts[c] * pred_counts[c] for c in LABELS) / (n * n)
    if p_e == 1.0:
        return 1.0
    return (p_o - p_e) / (1 - p_e)


Metric = Callable[[List[str], List[str]], float]


def bootstrap_ci(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    clusters: Sequence[str],
    metric: Metric,
    n_boot: int = 10_000,
    seed: int = 42,
    alpha: float = 0.05,
) -> Tuple[float, float]:
    """Percentile bootstrap interval that resamples whole clusters.

    NewsMTSC labels several targets in some sentences. Those rows are not
    independent, so we resample sentences (clusters), not rows, the same way
    the thesis does. Seeded, so the interval is reproducible.
    """
    groups: Dict[str, List[int]] = {}
    for i, c in enumerate(clusters):
        groups.setdefault(c, []).append(i)
    keys = list(groups)
    rng = random.Random(seed)
    scores = []
    for _ in range(n_boot):
        idx = [i for k in rng.choices(keys, k=len(keys)) for i in groups[k]]
        scores.append(metric([y_true[i] for i in idx], [y_pred[i] for i in idx]))
    scores.sort()
    low = scores[int((alpha / 2) * n_boot)]
    high = scores[min(int((1 - alpha / 2) * n_boot), n_boot - 1)]
    return low, high
