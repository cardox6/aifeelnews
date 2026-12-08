"""Repair the encoding glitches that reach us from feeds and crawled pages.

Three kinds of damage show up in production text:

* HTML entities passed through as text (``&nbsp;``, ``&#8212;``), sometimes
  escaped twice (``&amp;nbsp;``).
* Mojibake: UTF-8 bytes decoded as Windows-1252, so ``ä`` becomes ``Ã¤`` and
  a UTF-8 non-breaking space becomes ``Â`` plus a non-breaking space.
* Non-breaking and other odd spaces that break search and dedup.

``clean_text`` fixes them at the source (normalizer and crawl worker), so
stored rows, search vectors and the Cloud NL input are all clean.
"""

from __future__ import annotations

import html
import re
from typing import Optional, overload

# A UTF-8 lead byte (0xC2-0xF4) followed by 1-3 continuation bytes
# (0x80-0xBF), as they look after a wrong cp1252 decode. Correct German or
# French never puts a continuation-range char right after "Ã", "Â", "â" etc.,
# so matching only these runs leaves real accented text alone.
_CONT = "".join(
    bytes([b]).decode("cp1252", errors="ignore") or chr(b) for b in range(0x80, 0xC0)
)
_LEAD = "".join(bytes([b]).decode("cp1252") for b in range(0xC2, 0xF5))
_MOJIBAKE = re.compile(f"[{re.escape(_LEAD)}][{re.escape(_CONT)}]{{1,3}}")
_ENTITY = re.compile(r"&(#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")
_SPACES = re.compile(r"[\s\u00a0\u2007\u202f]+")
_ZERO_WIDTH = re.compile(r"[\u200b\ufeff]")


def _plausible(ch: str) -> bool:
    """True for what real mojibake decodes to: Latin letters and punctuation.

    Without this check, correct text such as "Spaß“" or "SPÖ“" also forms a
    valid UTF-8 byte pair when re-encoded, and would be "repaired" into an
    unrelated script (NKo, Hebrew, CJK).
    """
    return "\u0080" <= ch <= "\u024f" or "\u2000" <= ch <= "\u20cf"


def _decode_run(run: str) -> Optional[str]:
    """The repaired text for one suspicious run, or None to leave it alone."""
    try:
        fixed = run.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None
    return fixed if all(_plausible(c) for c in fixed) else None


def _repair_run(match: re.Match[str]) -> str:
    return _decode_run(match.group(0)) or match.group(0)


@overload
def clean_text(text: str) -> str: ...
@overload
def clean_text(text: None) -> None: ...
def clean_text(text: Optional[str]) -> Optional[str]:
    """Return ``text`` with entities decoded, mojibake repaired, spaces normalised."""
    if text is None:
        return None
    # Unescape until stable, so double-escaped entities are fully decoded.
    for _ in range(3):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    text = _MOJIBAKE.sub(_repair_run, text)
    text = _ZERO_WIDTH.sub("", text)
    return _SPACES.sub(" ", text).strip()


def has_text_artifacts(text: Optional[str]) -> bool:
    """True if ``clean_text`` would change more than whitespace."""
    if not text:
        return False
    mojibake = any(_decode_run(m.group(0)) for m in _MOJIBAKE.finditer(text))
    return bool(_ENTITY.search(text) or mojibake or "\u00a0" in text)
