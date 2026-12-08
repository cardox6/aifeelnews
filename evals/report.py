"""Turn saved scores into metrics.json and a markdown report.

Reads ``evals/results/<provider>_<split>.csv`` for whichever providers have
been scored, plus the local NewsMTSC files (for slices that need the
sentence, such as quotes). Writes only numbers and ids.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from evals.analysis import error_types, sentence_level_oracle, sweep_thresholds
from evals.metrics import (
    LABELS,
    accuracy,
    bootstrap_ci,
    cohen_kappa,
    confusion_matrix,
    label_from_score,
    macro_f1,
    per_class,
)
from evals.newsmtsc import load_split

RESULTS = Path(__file__).resolve().parent / "results"
SEED = Path(__file__).resolve().parents[1] / "app" / "seeds" / "seed_data.json"

# The cut each provider uses in production (app/config/sentiment.py).
PRODUCTION_THRESHOLD = {"vader": 0.05, "gcp_nl": 0.25}
PROVIDER_NAME = {"vader": "VADER (demo + fallback)", "gcp_nl": "Cloud NL (production)"}
SWEEP = [round(0.05 * i, 2) for i in range(0, 13)]

# Thesis results on the same 803-row test split, from bt-news-sentiment-eval
# results/summary.md (experiment phase closed 2026-08-04). 95% CIs are
# sentence-cluster bootstraps, B = 10,000, seed 42, as here.
THESIS = [
    ("RoBERTa-base, fine-tuned", 0.837, (0.809, 0.862), 0.758),
    ("GRU-TSC (published reference)", 0.830, (0.802, 0.858), 0.752),
    ("GPT-5.6 Terra, 5-shot", 0.821, (0.794, 0.848), 0.726),
    ("Claude Sonnet 5, 0-shot", 0.790, (0.759, 0.820), 0.687),
    ("DistilBERT, fine-tuned", 0.777, (0.746, 0.807), 0.669),
    ("VADER, sentence-level", 0.513, (0.477, 0.549), 0.277),
]


def _read(provider: str, split: str) -> Optional[List[Dict[str, str]]]:
    path = RESULTS / f"{provider}_{split}.csv"
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _evaluate(rows: List[Dict[str, str]], threshold: float, n_boot: int) -> Dict:
    y_true = [r["y_true"] for r in rows]
    y_pred = [label_from_score(float(r["score"]), threshold) for r in rows]
    clusters = [r["cluster"] for r in rows]
    return {
        "threshold": threshold,
        "n": len(rows),
        "macro_f1": macro_f1(y_true, y_pred),
        "macro_f1_ci": bootstrap_ci(y_true, y_pred, clusters, macro_f1, n_boot=n_boot),
        "kappa": cohen_kappa(y_true, y_pred),
        "kappa_ci": bootstrap_ci(y_true, y_pred, clusters, cohen_kappa, n_boot=n_boot),
        "accuracy": accuracy(y_true, y_pred),
        "per_class": per_class(y_true, y_pred),
        "confusion_matrix": confusion_matrix(y_true, y_pred),
        "error_types": error_types(y_true, y_pred),
        "predicted_share": {lab: y_pred.count(lab) / len(y_pred) for lab in LABELS},
    }


def _slices(rows: List[Dict[str, str]], threshold: float) -> Dict[str, Dict]:
    """Error rates on slices that explain *why* the model fails."""
    text = {e.id: e for e in load_split("test")}
    per_cluster: Dict[str, set] = {}
    for r in rows:
        per_cluster.setdefault(r["cluster"], set()).add(r["y_true"])

    def is_quote(r: Dict[str, str]) -> bool:
        s = text[r["id"]].sentence
        return any(q in s for q in ('"', "“", "”"))

    slices = {
        "all": lambda r: True,
        "mixed_targets": lambda r: len(per_cluster[r["cluster"]]) > 1,
        "contains_quote": is_quote,
        "no_quote": lambda r: not is_quote(r),
        "near_threshold": lambda r: abs(abs(float(r["score"])) - threshold) < 0.1,
    }
    out = {}
    for name, keep in slices.items():
        sub = [r for r in rows if keep(r)]
        if not sub:
            continue
        t = [r["y_true"] for r in sub]
        p = [label_from_score(float(r["score"]), threshold) for r in sub]
        out[name] = {
            "n": len(sub),
            "accuracy": accuracy(t, p),
            "macro_f1": macro_f1(t, p),
        }
    return out


def _seed_agreement() -> Optional[Dict]:
    """Provisional VADER label (title + description) vs the stored Cloud NL label.

    The bundled seed keeps the label production wrote after the crawl worker's
    annotateText call. Ingestion first writes a free VADER label from the
    title and description; this measures how often the two disagree.
    """
    from app.utils.sentiment import provisional_sentiment

    if not SEED.exists():
        return None
    arts = [
        a
        for a in json.loads(SEED.read_text(encoding="utf-8"))["articles"]
        if a.get("language") == "en"
    ]
    final = [a["sentiment_label"] for a in arts]
    prov = [
        provisional_sentiment(f"{a['title']} {a['description']}", "en")[0] for a in arts
    ]
    return {
        "n": len(arts),
        "agreement": accuracy(final, prov),
        "kappa": cohen_kappa(final, prov),
        "confusion_matrix_rows_cloud_nl_cols_vader": confusion_matrix(final, prov),
        "cloud_nl_label_share": {lab: final.count(lab) / len(final) for lab in LABELS},
    }


def _cm_table(cm: List[List[int]]) -> str:
    lines = [
        "| gold \\ predicted | negative | neutral | positive |",
        "|---|---:|---:|---:|",
    ]
    for label, row in zip(LABELS, cm):
        lines.append(f"| **{label}** | " + " | ".join(str(v) for v in row) + " |")
    return "\n".join(lines)


def _fmt_ci(ci: Tuple[float, float]) -> str:
    return f"{ci[0]:.3f}–{ci[1]:.3f}"


def build(n_boot: int = 10_000) -> Dict:
    test_rows = load_split("test")
    oracle = sentence_level_oracle(
        [e.cluster for e in test_rows], [e.label for e in test_rows]
    )
    gold = [e.label for e in test_rows]
    report: Dict = {
        "dataset": "NewsMTSC rw, Hamborg dev/test split (commit 6b838e0)",
        "sentence_level_ceiling": {
            "macro_f1": macro_f1(gold, oracle),
            "accuracy": accuracy(gold, oracle),
        },
        "providers": {},
        "seed_agreement": _seed_agreement(),
    }
    for provider, prod_t in PRODUCTION_THRESHOLD.items():
        test = _read(provider, "test")
        if test is None:
            continue
        entry: Dict = {"production": _evaluate(test, prod_t, n_boot)}
        dev = _read(provider, "dev")
        if dev is not None:
            sweep = sweep_thresholds(
                [float(r["score"]) for r in dev], [r["y_true"] for r in dev], SWEEP
            )
            best_t = max(sweep, key=lambda x: x[1])[0]
            entry["dev_sweep"] = sweep
            entry["dev_tuned"] = _evaluate(test, best_t, n_boot)
        entry["slices"] = _slices(test, prod_t)
        report["providers"][provider] = entry
    return report


def to_markdown(rep: Dict) -> str:
    md = ["# Sentiment eval: generated report", ""]
    md.append(
        "Generated by `python -m evals.run_eval report`. Do not edit by hand; "
        "the narrative is in [docs/EVAL_SENTIMENT.md](../../docs/EVAL_SENTIMENT.md)."
    )
    md += [
        "",
        f"Dataset: {rep['dataset']}, test split (803 target rows, 747 sentences).",
        "",
    ]
    md += ["## Headline (test split)", ""]
    md.append("| Model | Threshold | Macro F1 | 95% CI | κ | Accuracy |")
    md.append("|---|---:|---:|---|---:|---:|")
    for p, e in rep["providers"].items():
        for kind in ("production", "dev_tuned"):
            if kind not in e:
                continue
            m = e[kind]
            label = PROVIDER_NAME[p] + (
                ", threshold tuned on dev" if kind == "dev_tuned" else ""
            )
            md.append(
                f"| {label} | ±{m['threshold']:.2f} | {m['macro_f1']:.3f} | "
                f"{_fmt_ci(m['macro_f1_ci'])} | {m['kappa']:.3f} | {m['accuracy']:.3f} |"
            )
    ceil = rep["sentence_level_ceiling"]
    md.append(
        f"| *Majority-label oracle (one label per sentence)* | – | {ceil['macro_f1']:.3f} | – | – "
        f"| {ceil['accuracy']:.3f} |"
    )
    md += ["", "Thesis conditions on the same split, for comparison:", ""]
    md.append("| Thesis condition | Macro F1 | 95% CI | κ |")
    md.append("|---|---:|---|---:|")
    for name, f1, ci, k in THESIS:
        md.append(f"| {name} | {f1:.3f} | {_fmt_ci(ci)} | {k:.3f} |")

    for p, e in rep["providers"].items():
        m = e["production"]
        md += [
            "",
            f"## {PROVIDER_NAME[p]} at the production threshold (±{m['threshold']})",
            "",
        ]
        md.append(_cm_table(m["confusion_matrix"]))
        md += [
            "",
            "| Class | Precision | Recall | F1 | Support |",
            "|---|---:|---:|---:|---:|",
        ]
        for lab, s in m["per_class"].items():
            md.append(
                f"| {lab} | {s['precision']:.3f} | {s['recall']:.3f} | {s['f1']:.3f} | {s['support']} |"
            )
        et = m["error_types"]
        md += ["", "Error types: " + ", ".join(f"{k} {v}" for k, v in et.items()) + "."]
        md += ["", "| Slice | n | Accuracy | Macro F1 |", "|---|---:|---:|---:|"]
        for name, s in e["slices"].items():
            md.append(
                f"| {name} | {s['n']} | {s['accuracy']:.3f} | {s['macro_f1']:.3f} |"
            )
        if "dev_sweep" in e:
            md += ["", "Threshold sweep on dev (macro F1):", ""]
            md.append(
                "| ±t | " + " | ".join(f"{t:.2f}" for t, _ in e["dev_sweep"]) + " |"
            )
            md.append("|---|" + "---:|" * len(e["dev_sweep"]))
            md.append(
                "| F1 | " + " | ".join(f"{f:.3f}" for _, f in e["dev_sweep"]) + " |"
            )

    sa = rep.get("seed_agreement")
    if sa:
        md += [
            "",
            "## Provisional VADER vs stored Cloud NL label (bundled seed, English)",
            "",
        ]
        md.append(
            f"{sa['n']} articles. Agreement {sa['agreement']:.3f}, κ {sa['kappa']:.3f}. "
            "Rows: Cloud NL label stored by production. Columns: VADER on title + description."
        )
        md += ["", _cm_table(sa["confusion_matrix_rows_cloud_nl_cols_vader"])]
    return "\n".join(md) + "\n"


def main() -> int:
    rep = build()
    (RESULTS / "metrics.json").write_text(
        json.dumps(rep, indent=2) + "\n", encoding="utf-8"
    )
    (RESULTS / "REPORT.md").write_text(to_markdown(rep), encoding="utf-8")
    print(f"Wrote {RESULTS / 'metrics.json'} and {RESULTS / 'REPORT.md'}")
    return 0
