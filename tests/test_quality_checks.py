"""Ingestion data-quality checks: problems are counted, never dropped silently."""

from app.jobs.normalize_articles import normalize_articles
from app.utils.quality import QualityReport, guess_language, score_in_range


def _raw(**overrides):
    item = {
        "title": "Budget talks resume",
        "description": "The finance ministers met on Monday to discuss the plan.",
        "url": "https://example.com/a",
        "published_at": "2026-06-01T10:00:00Z",
        "source_name": "example",
        "language": "en",
    }
    item.update(overrides)
    return item


def test_guess_language_uses_stopwords_and_abstains_on_short_text() -> None:
    assert guess_language("The minister said that the plan is not ready") == "en"
    assert guess_language("Der Minister sagte, dass der Plan nicht fertig ist") == "de"
    assert guess_language("Merkel") is None


def test_score_in_range() -> None:
    assert score_in_range(-1.0) and score_in_range(1.0) and score_in_range(0.0)
    assert not score_in_range(1.01)
    assert not score_in_range(float("nan"))
    assert not score_in_range(None)


def test_normalizer_counts_each_reason_a_row_is_dropped() -> None:
    report = QualityReport()
    out = normalize_articles(
        [
            _raw(),
            _raw(description="   "),  # empty body
            _raw(url="https://example.com/b", published_at="not a date"),
            _raw(url="https://example.com/a?utm=x"),  # same canonical URL
            _raw(url="https://example.com/c", title="x" * 300),  # over the column limit
        ],
        report=report,
    )
    assert len(out) == 1
    assert report.counts == {
        "received": 5,
        "accepted": 1,
        "empty_body": 1,
        "bad_published_at": 1,
        "duplicate_url": 1,
        "over_length": 1,
    }


def test_normalizer_repairs_text_and_counts_the_repair() -> None:
    report = QualityReport()
    out = normalize_articles(
        [_raw(title="Pr&auml;sident&nbsp;spricht", description="Itâ€™s &#8212; fine")],
        report=report,
    )
    assert out[0]["title"] == "Präsident spricht"
    assert out[0]["description"] == "It’s — fine"
    assert report.counts["text_repaired"] == 1


def test_normalizer_keeps_but_counts_a_language_mismatch() -> None:
    report = QualityReport()
    out = normalize_articles(
        [
            _raw(
                language="de",
                description="The minister said that the plan is not ready for the vote.",
            )
        ],
        report=report,
    )
    assert len(out) == 1  # kept: the declared language may still be right
    assert report.counts["language_mismatch"] == 1
    assert report.examples["language_mismatch"] == ["https://example.com/a"]


def test_normalizer_flags_duplicate_titles_from_one_source() -> None:
    report = QualityReport()
    out = normalize_articles(
        [_raw(), _raw(url="https://example.com/syndicated")], report=report
    )
    assert len(out) == 2  # different URLs can be legitimately different pages
    assert report.counts["duplicate_title"] == 1


def test_report_as_log_fields_is_flat_and_json_friendly() -> None:
    report = QualityReport()
    report.add("empty_body", "https://example.com/z")
    fields = report.as_log_fields()
    assert fields["quality_empty_body"] == 1
    assert fields["quality_examples"] == {"empty_body": ["https://example.com/z"]}
