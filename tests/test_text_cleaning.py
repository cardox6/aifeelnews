"""Tests for app/utils/text_cleaning.py: the encoding glitches seen in prod."""

import pytest

from app.utils.text_cleaning import clean_text, has_text_artifacts


@pytest.mark.parametrize(
    "raw, expected",
    [
        # HTML entities that Mediastack passes through from RSS descriptions
        ("Kansas &#8212; Ag Growth", "Kansas — Ag Growth"),
        ("heart [&#8230;]", "heart […]"),
        ("Merz&nbsp;sagt", "Merz sagt"),
        # Double-escaped: &amp;nbsp; must not survive as a literal "&nbsp;"
        ("A&amp;nbsp;B", "A B"),
        # A real non-breaking space character becomes a normal space
        ("10 000 Euro", "10 000 Euro"),
        # UTF-8 read as Latin-1 / cp1252 (mojibake)
        ("PrÃ¤sident", "Präsident"),
        ("Itâ€™s fine", "It’s fine"),
        # The lone "Â" that a UTF-8 non-breaking space becomes in cp1252
        ("price:Â\u00a05", "price: 5"),
        # Runs of whitespace collapse; ends are trimmed
        ("  a \n\t b  ", "a b"),
    ],
)
def test_clean_text_repairs_known_glitches(raw: str, expected: str) -> None:
    assert clean_text(raw) == expected


def test_clean_text_leaves_correct_text_alone() -> None:
    # Real German and French must not be "repaired" into something else.
    for good in [
        "Größe und Übermut",
        "déjà vu",
        "Ärger in Österreich",
        "Â is a letter",
    ]:
        assert clean_text(good) == good


def test_clean_text_passes_none_through() -> None:
    assert clean_text(None) is None


def test_has_text_artifacts_flags_what_clean_text_would_fix() -> None:
    assert has_text_artifacts("a&nbsp;b")
    assert has_text_artifacts("PrÃ¤sident")
    assert has_text_artifacts("x &#8212; y")
    assert not has_text_artifacts("Präsident — fine")
