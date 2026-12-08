"""Data-quality counts over the stored articles, for ``GET /metrics``.

Each number is a cheap aggregate query, so the endpoint stays fast. They
answer "is the stored data still trustworthy?", which the ingestion-time
counters cannot answer after the fact. The same checks are written for
BigQuery in docs/QUALITY_SQL.md.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.models.article import Article
from app.models.sentiment_analysis import SentimentAnalysis

logger = logging.getLogger(__name__)

# Substrings that only appear in text that clean_text would have repaired.
# A lone "Â" is left out on purpose: it is rare but legitimate in names.
_ARTIFACT_MARKERS = ("&nbsp;", "&#", "&amp;", "Ã", "â€")


def data_quality_summary(db: Session) -> Dict[str, Any]:
    articles = db.execute(select(func.count(Article.id))).scalar() or 0

    empty_description = (
        db.execute(
            select(func.count(Article.id)).where(
                or_(
                    Article.description.is_(None),
                    func.trim(Article.description) == "",
                )
            )
        ).scalar()
        or 0
    )

    artifact_filters = [
        col.contains(marker)
        for marker in _ARTIFACT_MARKERS
        for col in (Article.title, Article.description)
    ]
    text_artifacts = (
        db.execute(
            select(func.count(Article.id)).where(or_(*artifact_filters))
        ).scalar()
        or 0
    )

    score_out_of_range = (
        db.execute(
            select(func.count(Article.id)).where(
                or_(Article.sentiment_score < -1, Article.sentiment_score > 1)
            )
        ).scalar()
        or 0
    )

    # Rows beyond the first for each (source, title): syndicated copies or
    # re-published URLs of one story.
    groups = (
        select(func.count(Article.id).label("n"))
        .group_by(Article.source_id, func.lower(Article.title))
        .having(func.count(Article.id) > 1)
        .subquery()
    )
    duplicate_titles = (
        db.execute(select(func.coalesce(func.sum(groups.c.n - 1), 0))).scalar() or 0
    )

    # Articles with no sentiment_analyses row. In the live pipeline these
    # still show the provisional VADER label from ingestion. (The demo seed
    # ships final labels without analysis rows, so it reports all of them.)
    no_analysis_record = (
        db.execute(
            select(func.count(Article.id)).where(
                ~exists().where(SentimentAnalysis.article_id == Article.id)
            )
        ).scalar()
        or 0
    )

    scored_by_provider = {
        str(row.provider): row.n
        for row in db.execute(
            select(
                SentimentAnalysis.provider,
                func.count(func.distinct(SentimentAnalysis.article_id)).label("n"),
            ).group_by(SentimentAnalysis.provider)
        )
    }

    return {
        "articles": articles,
        "empty_description": empty_description,
        "text_artifacts": text_artifacts,
        "score_out_of_range": score_out_of_range,
        "duplicate_titles": int(duplicate_titles),
        "no_analysis_record": no_analysis_record,
        "scored_by_provider": scored_by_provider,
    }


# /metrics is public (rate-limited per IP), so the scans above run at most
# once per TTL per process instead of on every request.
_cache: Dict[str, Any] = {}


def cached_data_quality_summary(
    db: Session, ttl_seconds: float = 300, now: Optional[float] = None
) -> Dict[str, Any]:
    """``data_quality_summary`` with a per-process TTL cache.

    A failure returns an error marker instead of raising, so a slow or
    broken quality query never takes down /metrics (which the deploy
    pipeline uses as a health gate).
    """
    now = time.monotonic() if now is None else now
    cached_at = _cache.get("at")
    if cached_at is not None and now - cached_at < ttl_seconds:
        return _cache["value"]  # type: ignore[no-any-return]
    try:
        value = data_quality_summary(db)
    except Exception:
        logger.error("data quality summary failed", exc_info=True)
        return {"error": "data quality summary unavailable"}
    _cache.update(at=now, value=value)
    return value
