"""Tests for the failure-mode helpers in evals/analysis.py."""

from evals.analysis import error_types, sentence_level_oracle, sweep_thresholds


def test_error_types_split_mistakes_into_flips_misses_and_false_alarms() -> None:
    y_true = ["positive", "negative", "positive", "neutral", "neutral"]
    y_pred = ["negative", "neutral", "positive", "positive", "neutral"]
    assert error_types(y_true, y_pred) == {
        "correct": 2,
        "polarity_flip": 1,  # positive called negative (or the reverse)
        "missed_sentiment": 1,  # gold had a polarity, model said neutral
        "false_sentiment": 1,  # gold neutral, model gave a polarity
    }


def test_oracle_gives_every_target_its_sentence_majority_label() -> None:
    # Sentence "a" has two targets with opposite gold labels. A model that
    # outputs one label per sentence can get at most one of them right.
    clusters = ["a", "a", "a", "b"]
    y_true = ["positive", "positive", "negative", "neutral"]
    assert sentence_level_oracle(clusters, y_true) == [
        "positive",
        "positive",
        "positive",
        "neutral",
    ]


def test_sweep_returns_macro_f1_for_each_threshold() -> None:
    scores = [0.9, -0.9, 0.1]
    y_true = ["positive", "negative", "neutral"]
    sweep = dict(sweep_thresholds(scores, y_true, [0.05, 0.2]))
    assert sweep[0.2] == 1.0  # 0.1 falls inside the neutral band
    assert sweep[0.05] < 1.0  # 0.1 is now called positive
