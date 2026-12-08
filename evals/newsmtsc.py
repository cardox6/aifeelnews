"""NewsMTSC (Hamborg & Donnay, 2021): download, verify and load.

NewsMTSC is a target-dependent sentiment dataset: each row is one sentence
from a political news article plus one named target in it, labelled for how
the sentence treats that target. The dataset is MIT-licensed. Cite the paper
when you use it.

We use the same files and split as the thesis (bt-news-sentiment-eval):
Hamborg's own dev (343 rows) / test (803 rows) split of the published
``test-rw`` set, pinned to commit 6b838e0 and checked by sha256. The files
land in ``evals/data/`` and are gitignored, because they contain publisher
sentences and this repo only ships its own seed.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

COMMIT = "6b838e00f54423c253806327a0ae24dbffa24c9e"
_BASE = (
    f"https://raw.githubusercontent.com/fhamborg/NewsMTSC/{COMMIT}"
    "/NewsSentiment/experiments/default/datasets/newsmtsc-rw-hf"
)
# split -> (sha256, line count); same pins as the thesis download script.
FILES: Dict[str, Tuple[str, int]] = {
    "dev": ("78b5dde35a97b452035c07c142fac5ecf44dd998217921cff62a1519ed01e952", 343),
    "test": ("9bb6bf992bda28dda7eb0508a55964dbdd1b4a4a0dcc66f5c5417943a854eb2b", 803),
}
DEFAULT_ROOT = Path(__file__).resolve().parent / "data"
_POLARITY = {-1: "negative", 0: "neutral", 1: "positive"}


@dataclass(frozen=True)
class Example:
    id: str
    sentence: str
    mention: str
    label: str
    cluster: str  # same value for every target in one sentence


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download(root: Path = DEFAULT_ROOT) -> None:
    """Fetch any missing split, then verify every split's checksum."""
    (root / "rw").mkdir(parents=True, exist_ok=True)
    for split, (sha, lines) in FILES.items():
        dest = root / "rw" / f"{split}.jsonl"
        if not dest.exists():
            print(f"Downloading {split}.jsonl")
            req = urllib.request.Request(
                f"{_BASE}/{split}.jsonl", headers={"User-Agent": "aifeelnews-eval"}
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                dest.write_bytes(resp.read())
        got = _sha256(dest)
        n = len(dest.read_text(encoding="utf-8").splitlines())
        if got != sha or n != lines:
            raise RuntimeError(
                f"{dest} does not match the pinned file "
                f"(sha256 {got[:12]}, {n} lines; expected {sha[:12]}, {lines})."
            )
        print(f"  {split}.jsonl: {n} rows, sha256 OK")


def load_split(split: str, root: Optional[Path] = None) -> List[Example]:
    path = (root or DEFAULT_ROOT) / "rw" / f"{split}.jsonl"
    if not path.exists():
        raise FileNotFoundError(
            f"{path} is missing. Run `python -m evals.run_eval download` first."
        )
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        sentence = r["sentence"]
        out.append(
            Example(
                id=str(r["id"]),
                sentence=sentence,
                mention=r["mention"],
                label=_POLARITY[int(r["polarity"])],
                cluster=hashlib.sha1(sentence.encode("utf-8")).hexdigest()[:12],
            )
        )
    return out
