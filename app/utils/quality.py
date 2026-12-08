"""Lightweight data-quality checks for the ingestion pipeline.

The rule: a bad record is never dropped silently. Every check either drops
the row *and counts why*, or keeps the row and counts a warning. The
counts go into one structured log line per run (see ``run_ingestion``), which
Cloud Logging can turn into a log-based metric and an alert. That is
cheaper than a new table, and it is the same pattern the existing
``ingestion_runs`` metric uses.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional

_MAX_EXAMPLES = 5

# Short, high-frequency function words. Small on purpose: this is a sanity
# check on Mediastack's declared language, not a language detector.
_STOPWORDS = {
    "en": {"the", "and", "of", "to", "is", "that", "for", "with", "was", "on", "not"},
    "de": {
        "der",
        "die",
        "das",
        "und",
        "ist",
        "nicht",
        "mit",
        "dass",
        "auf",
        "für",
        "ein",
    },
}
_WORD = re.compile(r"[a-zäöüß]+")


def guess_language(text: str, min_hits: int = 3) -> Optional[str]:
    """Return "en" or "de" if one clearly wins on stopwords, else None."""
    words = _WORD.findall(text.lower())
    hits = {lang: sum(w in stop for w in words) for lang, stop in _STOPWORDS.items()}
    best = max(hits, key=lambda k: hits[k])
    others = max(v for k, v in hits.items() if k != best)
    if hits[best] < min_hits or hits[best] < 2 * others:
        return None
    return best


def score_in_range(score: Optional[float]) -> bool:
    """Sentiment scores from VADER and Cloud NL are defined on [-1, 1]."""
    return score is not None and not math.isnan(score) and -1.0 <= score <= 1.0


@dataclass
class QualityReport:
    """Per-run counters, with a few example URLs per check for debugging."""

    counts: Counter = field(default_factory=Counter)
    examples: Dict[str, List[str]] = field(default_factory=dict)

    def add(self, check: str, example: Optional[str] = None) -> None:
        self.counts[check] += 1
        if example is not None:
            bucket = self.examples.setdefault(check, [])
            if len(bucket) < _MAX_EXAMPLES:
                bucket.append(example)

    def as_log_fields(self) -> Dict[str, object]:
        """Flat fields for a structured log line (one key per counter)."""
        fields: Dict[str, object] = {f"quality_{k}": v for k, v in self.counts.items()}
        fields["quality_examples"] = self.examples
        return fields
