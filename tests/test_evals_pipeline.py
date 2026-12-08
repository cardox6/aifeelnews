"""Tests for the NewsMTSC loader and the eval runner (no network, no GCP)."""

import csv
import json
from pathlib import Path

from evals.newsmtsc import load_split
from evals.run_eval import estimate_units, score_split

ROWS = [
    {
        "mention": "Ann",
        "polarity": 1,
        "from": 0,
        "to": 3,
        "sentence": "Ann won the vote.",
        "id": "s1_Ann_0_3",
    },
    {
        "mention": "Bob",
        "polarity": -1,
        "from": 20,
        "to": 23,
        "sentence": "Ann praised it, but Bob lost.",
        "id": "s2_Bob_20_23",
    },
    {
        "mention": "Ann",
        "polarity": 1,
        "from": 0,
        "to": 3,
        "sentence": "Ann praised it, but Bob lost.",
        "id": "s2_Ann_0_3",
    },
    {
        "mention": "Cy",
        "polarity": 0,
        "from": 0,
        "to": 2,
        "sentence": "Cy spoke on Tuesday.",
        "id": "s3_Cy_0_2",
    },
]


def _write_split(root: Path, split: str = "test") -> None:
    (root / "rw").mkdir(parents=True)
    with (root / "rw" / f"{split}.jsonl").open("w", encoding="utf-8") as f:
        for r in ROWS:
            f.write(json.dumps(r) + "\n")


def test_load_split_maps_polarity_and_groups_targets_by_sentence(
    tmp_path: Path,
) -> None:
    _write_split(tmp_path)
    examples = load_split("test", root=tmp_path)
    assert [e.label for e in examples] == [
        "positive",
        "negative",
        "positive",
        "neutral",
    ]
    # Two targets in the same sentence share a cluster, so the bootstrap
    # resamples them together.
    assert examples[1].cluster == examples[2].cluster
    assert examples[0].cluster != examples[1].cluster


def test_estimate_units_rounds_each_request_up_to_1000_chars(tmp_path: Path) -> None:
    _write_split(tmp_path)
    examples = load_split("test", root=tmp_path)
    # Three distinct sentences, each under 1,000 chars -> 3 units, because the
    # runner scores each sentence once and reuses it for every target.
    assert estimate_units(examples) == 3


def test_score_split_writes_ids_and_scores_but_never_the_sentence(
    tmp_path: Path,
) -> None:
    _write_split(tmp_path)
    examples = load_split("test", root=tmp_path)
    calls = []

    def fake_scorer(text: str) -> tuple[float, float | None]:
        calls.append(text)
        return (0.5, 1.0)

    out = tmp_path / "scores.csv"
    score_split(examples, fake_scorer, out)
    assert len(calls) == 3  # one call per unique sentence

    with out.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["id"] for r in rows] == [e.id for e in examples]
    assert rows[0]["score"] == "0.5"
    joined = out.read_text(encoding="utf-8")
    for r in ROWS:
        assert r["sentence"] not in joined  # publisher text stays out of git


def test_score_split_resumes_without_rescoring(tmp_path: Path) -> None:
    _write_split(tmp_path)
    examples = load_split("test", root=tmp_path)
    out = tmp_path / "scores.csv"
    score_split(examples[:1], lambda t: (0.1, None), out)

    calls = []

    def scorer(text: str) -> tuple[float, float | None]:
        calls.append(text)
        return (0.2, None)

    score_split(examples, scorer, out)
    # The first sentence was already scored, so a rerun after a crash does
    # not pay for it again.
    assert len(calls) == 2


def test_score_split_keeps_finished_scores_when_a_run_crashes(tmp_path: Path) -> None:
    _write_split(tmp_path)
    examples = load_split("test", root=tmp_path)
    out = tmp_path / "scores.csv"
    calls: list[str] = []

    def flaky(text: str) -> tuple[float, float | None]:
        calls.append(text)
        if len(calls) == 2:
            raise RuntimeError("quota exceeded")
        return (0.3, 1.0)

    try:
        score_split(examples, flaky, out)
    except RuntimeError:
        pass

    calls.clear()
    score_split(examples, lambda t: (calls.append(t), (0.4, 1.0))[1], out)
    # Only the sentence that crashed and the one never reached are scored
    # again; the first sentence was saved before the crash.
    assert len(calls) == 2


def test_a_limited_rerun_does_not_discard_earlier_scores(tmp_path: Path) -> None:
    _write_split(tmp_path)
    examples = load_split("test", root=tmp_path)
    out = tmp_path / "scores.csv"
    score_split(examples, lambda t: (0.1, None), out)
    score_split(examples[:1], lambda t: (0.9, None), out)

    calls: list[str] = []
    score_split(examples, lambda t: (calls.append(t), (0.2, None))[1], out)
    assert calls == []  # everything was still cached


def test_gcp_scorer_refuses_a_swallowed_api_error(monkeypatch) -> None:
    """The app client returns ("neutral", 0.0, None) on any API error. The
    eval must not save that as a real score."""
    import pytest

    import app.utils.gcp_nlp as gcp_nlp
    from evals.run_eval import gcp_nl_scorer

    class _Client:
        def analyze_sentiment(self, text: str, language: str = "en"):
            return ("neutral", 0.0, None)

    monkeypatch.setattr(gcp_nlp, "GcpNlpClient", lambda: _Client())
    with pytest.raises(RuntimeError, match="no magnitude"):
        gcp_nl_scorer()("some sentence")
