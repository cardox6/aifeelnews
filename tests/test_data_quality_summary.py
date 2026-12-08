"""Stored-data quality summary served on /metrics (app/crud/quality.py)."""

from datetime import datetime, timezone
from typing import Any

from app.crud.quality import data_quality_summary
from app.models.article import Article
from app.models.sentiment_analysis import SentimentAnalysis
from app.models.source import Source

WHEN = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def _article(id_: int, **kw: Any) -> Article:
    fields = {
        "source_id": 1,
        "title": f"Title {id_}",
        "description": "A clean description.",
        "url": f"https://example.com/{id_}",
        "published_at": WHEN,
        "sentiment_score": 0.1,
    }
    fields.update(kw)
    return Article(id=id_, **fields)


def test_summary_counts_each_problem(test_db: Any) -> None:
    test_db.add(Source(id=1, name="bbc"))
    test_db.add_all(
        [
            _article(1),
            _article(2, description="  "),
            _article(3, description="Merz&nbsp;sagt"),
            _article(4, title="PrÃ¤sident"),
            _article(5, sentiment_score=1.7),
            _article(6, title="Title 1"),  # same title, same source
        ]
    )
    test_db.flush()
    test_db.add(
        SentimentAnalysis(
            article_id=1,
            provider="GCP_NL",
            model_name="gcp_nl_v1",
            score=0.1,
            label="neutral",
            language="en",
        )
    )
    test_db.add(
        SentimentAnalysis(
            article_id=2,
            provider="VADER",
            model_name="vader_lexicon",
            score=0.1,
            label="neutral",
            language="en",
        )
    )
    test_db.commit()

    s = data_quality_summary(test_db)
    assert s == {
        "articles": 6,
        "empty_description": 1,
        "text_artifacts": 2,
        "score_out_of_range": 1,
        "duplicate_titles": 1,
        "no_analysis_record": 4,  # no SentimentAnalysis row yet
        "scored_by_provider": {"GCP_NL": 1, "VADER": 1},
    }


def test_summary_on_empty_database(test_db: Any) -> None:
    s = data_quality_summary(test_db)
    assert s["articles"] == 0
    assert s["no_analysis_record"] == 0
    assert s["scored_by_provider"] == {}


def test_cached_summary_reuses_the_result_within_the_ttl(test_db: Any) -> None:
    from app.crud import quality

    quality._cache.clear()
    first = quality.cached_data_quality_summary(test_db, ttl_seconds=300, now=1000.0)
    test_db.add(Source(id=1, name="bbc"))
    test_db.add(_article(1))
    test_db.commit()
    # Within the TTL the cached numbers are served: /metrics is public and
    # must not run these scans on every request.
    assert quality.cached_data_quality_summary(test_db, 300, now=1200.0) == first
    assert (
        quality.cached_data_quality_summary(test_db, 300, now=1400.0)["articles"] == 1
    )


def test_cached_summary_degrades_instead_of_failing(monkeypatch: Any) -> None:
    from app.crud import quality

    quality._cache.clear()

    def boom(_db: Any) -> dict:
        raise RuntimeError("db down")

    monkeypatch.setattr(quality, "data_quality_summary", boom)
    assert quality.cached_data_quality_summary(None, now=1.0) == {
        "error": "data quality summary unavailable"
    }
