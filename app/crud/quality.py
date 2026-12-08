"""Data-quality counts over the stored articles, for ``GET /metrics``.

Each number is a cheap aggregate query, so the endpoint stays fast. They
answer "is the stored data still trustworthy?", which the ingestion-time
counters cannot answer after the fact. The same checks are written for
BigQuery in docs/QUALITY_SQL.md.
"""

from __future__ import annotations

from typing import Any, Dict

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.models.article import Article
from app.models.sentiment_analysis import SentimentAnalysis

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
