#!/usr/bin/env python3
"""Phase 3 — Stricter Held-Out Evaluation Harness for Uqab 1.1 / 2.0.

Scores model outputs across four axes:
  1. Script purity & diacritic density (`marks/word`, zero-mark %, Urdu-drift %,
     Devanagari-leakage %, pass rate under Phase 1 Quality Gate)
  2. Copula / grammar probes (`چھُ / چھےٚ / چھِ / چھُس / چھَس / چھِو`, ergative)
  3. Core everyday vocabulary & honesty / script-conversion probes
  4. Full `FLORES+ dev` / `devtest` metrics (`chrF++` and `BLEU`)
     - Uses `sacrebleu` when installed for exact official scoring.
     - Falls back to a deterministic pure-Python `chrF++` (char n-gram 1..6 + word 1..2)
       and `BLEU` (brevity-penalized 1..4-gram precision) implementation, clearly marked.

Usage:
    # Score probe predictions JSONL: [{"id": "...", "prediction": "..."}]
    python3 scripts/kashmiri_qa/eval_harness.py \\
        --probes data/uqab_11/heldout_probes.jsonl \\
        --probe-preds outputs/my_model_probes.jsonl \\
        --flores-refs /path/to/flores_devtest_kas_Arab.jsonl \\
        --flores-preds outputs/my_model_flores.jsonl \\
        --output data/uqab_11/eval_report.json
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import canonicalize_kashmiri
from scripts.kashmiri_qa.scorer import (
    QualityConfig,
    assess_kashmiri_text,
    compute_diacritic_density,
    detect_script_purity,
)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]


# ---------------------------------------------------------------------------
# Translation Metrics: chrF++ and BLEU (sacrebleu when available, stdlib fallback)
# ---------------------------------------------------------------------------
def _tokenize_words(text: str) -> list[str]:
    return re.findall(r"[\w\u0600-\u06ff]+", canonicalize_kashmiri(text)["normalized"], flags=re.UNICODE)


def _ngram_counts(seq: list[str] | str, n: int) -> Counter[Any]:
    if len(seq) < n:
        return Counter()
    return Counter(tuple(seq[i : i + n]) if isinstance(seq, list) else seq[i : i + n] for i in range(len(seq) - n + 1))


def compute_bleu_fallback(preds: list[str], refs: list[str], max_n: int = 4) -> float:
    """Corpus BLEU (0..100) with smooth-eps=0.1 for zero-count higher n-grams."""
    if not preds or len(preds) != len(refs):
        return 0.0
    clipped = [0] * max_n
    totals = [0] * max_n
    pred_len = 0
    ref_len = 0
    for p, r in zip(preds, refs):
        pt = _tokenize_words(p)
        rt = _tokenize_words(r)
        pred_len += len(pt)
        ref_len += len(rt)
        for n in range(1, max_n + 1):
            pc = _ngram_counts(pt, n)
            rc = _ngram_counts(rt, n)
            totals[n - 1] += sum(pc.values())
            clipped[n - 1] += sum(min(v, rc[k]) for k, v in pc.items())
    if pred_len == 0:
        return 0.0
    bp = 1.0 if pred_len > ref_len else math.exp(1.0 - (ref_len / max(1, pred_len)))
    log_sum = 0.0
    for c, t in zip(clipped, totals):
        if t == 0:
            return 0.0
        prec = (c / t) if c > 0 else (0.1 / t)
        log_sum += math.log(prec)
    return round(100.0 * bp * math.exp(log_sum / max_n), 2)


def compute_chrfpp_fallback(preds: list[str], refs: list[str], char_order: int = 6, word_order: int = 2, beta: float = 2.0) -> float:
    """Corpus chrF++ (0..100): averaged character (1..6) + word (1..2) F_beta."""
    if not preds or len(preds) != len(refs):
        return 0.0
    f_scores: list[float] = []
    b2 = beta * beta

    # Character orders (whitespace stripped inside character string)
    for n in range(1, char_order + 1):
        match = p_tot = r_tot = 0
        for p, r in zip(preds, refs):
            ps = re.sub(r"\s+", "", canonicalize_kashmiri(p)["normalized"])
            rs = re.sub(r"\s+", "", canonicalize_kashmiri(r)["normalized"])
            pc = _ngram_counts(ps, n)
            rc = _ngram_counts(rs, n)
            p_tot += sum(pc.values())
            r_tot += sum(rc.values())
            match += sum(min(v, rc[k]) for k, v in pc.items())
        prec = match / p_tot if p_tot else 0.0
        rec = match / r_tot if r_tot else 0.0
        f = ((1 + b2) * prec * rec / (b2 * prec + rec)) if (prec + rec) else 0.0
        f_scores.append(f)

    # Word orders
    for n in range(1, word_order + 1):
        match = p_tot = r_tot = 0
        for p, r in zip(preds, refs):
            pt = _tokenize_words(p)
            rt = _tokenize_words(r)
            pc = _ngram_counts(pt, n)
            rc = _ngram_counts(rt, n)
            p_tot += sum(pc.values())
            r_tot += sum(rc.values())
            match += sum(min(v, rc[k]) for k, v in pc.items())
        prec = match / p_tot if p_tot else 0.0
        rec = match / r_tot if r_tot else 0.0
        f = ((1 + b2) * prec * rec / (b2 * prec + rec)) if (prec + rec) else 0.0
        f_scores.append(f)

    return round(100.0 * sum(f_scores) / len(f_scores), 2) if f_scores else 0.0


def score_translation_metrics(preds: list[str], refs: list[str]) -> dict[str, Any]:
    """Compute chrF++ and BLEU using sacrebleu when available, else built-in fallback."""
    if not preds or not refs or len(preds) != len(refs):
        return {"count": 0, "error": "empty_or_mismatched_lengths"}
    try:
        import sacrebleu  # type: ignore

        chrf = sacrebleu.corpus_chrf(preds, [refs], word_order=2)
        bleu = sacrebleu.corpus_bleu(preds, [refs])
        return {
            "backend": "sacrebleu",
            "count": len(preds),
            "chrf_pp": round(float(chrf.score), 2),
            "bleu": round(float(bleu.score), 2),
        }
    except ImportError:
        return {
            "backend": "stdlib_fallback",
            "count": len(preds),
            "chrf_pp": compute_chrfpp_fallback(preds, refs),
            "bleu": compute_bleu_fallback(preds, refs),
        }


# ---------------------------------------------------------------------------
# Quality, Script Purity & Probe Scorers
# ---------------------------------------------------------------------------
def score_kashmiri_outputs(texts: list[str]) -> dict[str, Any]:
    """Aggregate script purity, diacritic density, and QA pass rates across outputs."""
    if not texts:
        return {"count": 0}
    cfg = QualityConfig(min_words=1, max_words=600)
    total_words = 0
    total_marks = 0
    zero_mark = 0
    urdu_drift = 0
    dev_leak = 0
    qa_pass = 0
    qa_gold = 0
    tiers: Counter[str] = Counter()

    for t in texts:
        res = assess_kashmiri_text(t, config=cfg)
        d = compute_diacritic_density(res.normalized or t)
        p = detect_script_purity(t, normalized_text=res.normalized or t)
        total_words += d["arabic_words"]
        total_marks += d["diacritic_marks"]
        if d["diacritic_marks"] == 0:
            zero_mark += 1
        if p["urdu_word_count"] >= 2 or p["hard_urdu_char_count"] > 0 or (p["urdu_word_count"] >= 1 and p["urdu_word_ratio"] > 0.12):
            urdu_drift += 1
        if p["devanagari_count"] > 0:
            dev_leak += 1
        if res.passed:
            qa_pass += 1
        if res.tier == "gold":
            qa_gold += 1
        tiers[res.tier] += 1

    n = len(texts)
    return {
        "count": n,
        "marks_per_word": round(total_marks / total_words, 4) if total_words else 0.0,
        "zero_mark_rate_pct": round(100.0 * zero_mark / n, 2),
        "urdu_drift_rate_pct": round(100.0 * urdu_drift / n, 2),
        "devanagari_leak_rate_pct": round(100.0 * dev_leak / n, 2),
        "qa_pass_rate_pct": round(100.0 * qa_pass / n, 2),
        "qa_gold_rate_pct": round(100.0 * qa_gold / n, 2),
        "tiers": dict(tiers),
    }


def score_probes(probes: list[dict[str, Any]], preds_by_id: dict[str, str]) -> dict[str, Any]:
    """Score vocabulary, copula/grammar, script-conversion, and honesty probes."""
    by_cat: dict[str, list[bool]] = {}
    details: list[dict[str, Any]] = []
    passed_count = 0

    for probe in probes:
        pid = str(probe["id"])
        cat = str(probe.get("category", "general"))
        pred_raw = preds_by_id.get(pid, "")
        pred_norm = canonicalize_kashmiri(pred_raw)["normalized"]

        expected_any = [canonicalize_kashmiri(x)["normalized"] for x in probe.get("expected_any", [])]
        forbidden_any = [x for x in probe.get("forbidden_any", [])]

        has_expected = any(tok in pred_norm or tok in pred_raw for tok in expected_any) if expected_any else bool(pred_raw.strip())
        hit_forbidden = [tok for tok in forbidden_any if tok in pred_raw or tok in pred_norm]
        purity = detect_script_purity(pred_raw, normalized_text=pred_norm)
        density = compute_diacritic_density(pred_norm)

        ok = bool(pred_raw.strip()) and has_expected and not hit_forbidden and purity["devanagari_count"] == 0
        if ok:
            passed_count += 1
        by_cat.setdefault(cat, []).append(ok)
        details.append(
            {
                "id": pid,
                "category": cat,
                "passed": ok,
                "has_expected": has_expected,
                "forbidden_hits": hit_forbidden,
                "marks_per_word": density["marks_per_word"],
                "urdu_word_hits": purity["urdu_function_word_hits"],
                "devanagari_count": purity["devanagari_count"],
                "prediction": pred_raw[:200],
            }
        )

    cat_summary = {
        cat: {
            "passed": sum(vals),
            "total": len(vals),
            "accuracy_pct": round(100.0 * sum(vals) / len(vals), 2) if vals else 0.0,
        }
        for cat, vals in sorted(by_cat.items())
    }
    total = len(probes)
    return {
        "total": total,
        "passed": passed_count,
        "accuracy_pct": round(100.0 * passed_count / total, 2) if total else 0.0,
        "by_category": cat_summary,
        "output_quality": score_kashmiri_outputs([preds_by_id.get(str(p["id"]), "") for p in probes if str(p["id"]) in preds_by_id]),
        "details": details,
    }


def _extract_texts(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for r in rows:
        for k in keys:
            if k in r:
                out.append(str(r[k]))
                break
        else:
            out.append("")
    return out


def render_eval_markdown(report: dict[str, Any]) -> str:
    lines = ["# Uqab Held-Out Evaluation Report", ""]
    if "probes" in report:
        pr = report["probes"]
        lines += [
            f"## Targeted Probes ({pr['passed']}/{pr['total']} — **{pr['accuracy_pct']:.1f}%**)",
            "",
            "| Category | Passed | Total | Accuracy |",
            "| --- | ---: | ---: | ---: |",
        ]
        for cat, st in pr["by_category"].items():
            lines.append(f"| `{cat}` | {st['passed']} | {st['total']} | {st['accuracy_pct']:.1f}% |")
        oq = pr.get("output_quality", {})
        if oq.get("count"):
            lines += [
                "",
                f"- **Diacritic density:** `{oq['marks_per_word']:.3f}` marks/word (`{oq['zero_mark_rate_pct']:.1f}%` zero-mark)",
                f"- **Urdu drift rate:** `{oq['urdu_drift_rate_pct']:.1f}%` | **Devanagari leakage:** `{oq['devanagari_leak_rate_pct']:.1f}%`",
                f"- **QA Gate pass rate:** `{oq['qa_pass_rate_pct']:.1f}%` (gold: `{oq['qa_gold_rate_pct']:.1f}%`)",
                "",
            ]
    for key in ("flores_dev", "flores_devtest", "translation_eval"):
        if key in report:
            tr = report[key]
            m = tr.get("metrics", {})
            q = tr.get("output_quality", {})
            lines += [
                f"## `{key}` (n={m.get('count', 0)}, backend=`{m.get('backend', 'n/a')}`)",
                "",
                f"- **chrF++:** `{m.get('chrf_pp', 0.0):.2f}` | **BLEU:** `{m.get('bleu', 0.0):.2f}`",
                f"- **Diacritic density:** `{q.get('marks_per_word', 0.0):.3f}` marks/word | **Urdu drift:** `{q.get('urdu_drift_rate_pct', 0.0):.1f}%` | **Devanagari leak:** `{q.get('devanagari_leak_rate_pct', 0.0):.1f}%`",
                "",
            ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probes", type=Path, default=None)
    parser.add_argument("--probe-preds", type=Path, default=None)
    parser.add_argument("--flores-dev-refs", type=Path, default=None)
    parser.add_argument("--flores-dev-preds", type=Path, default=None)
    parser.add_argument("--flores-devtest-refs", type=Path, default=None)
    parser.add_argument("--flores-devtest-preds", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    report: dict[str, Any] = {}

    if args.probes and args.probe_preds:
        probes = _load_jsonl(args.probes)
        pred_rows = _load_jsonl(args.probe_preds)
        preds_by_id = {str(r.get("id", "")): str(r.get("prediction", r.get("output", ""))) for r in pred_rows}
        report["probes"] = score_probes(probes, preds_by_id)

    for tag, ref_path, pred_path in (
        ("flores_dev", args.flores_dev_refs, args.flores_dev_preds),
        ("flores_devtest", args.flores_devtest_refs, args.flores_devtest_preds),
    ):
        if ref_path and pred_path:
            refs = _extract_texts(_load_jsonl(ref_path), ("kashmiri", "text", "reference", "sentence_kas_Arab"))
            preds = _extract_texts(_load_jsonl(pred_path), ("prediction", "kashmiri", "text", "output"))
            report[tag] = {
                "metrics": score_translation_metrics(preds, refs),
                "output_quality": score_kashmiri_outputs(preds),
            }

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(render_eval_markdown(report))


if __name__ == "__main__":
    main()
