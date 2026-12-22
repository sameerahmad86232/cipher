#!/usr/bin/env python3
"""Audit local or Modal Kashmiri corpora with the Phase 1 Quality Gate.

Supports JSONL, JSON (`lexicon.json`, `public-corpus.json`, `*-ocr.json`, etc.),
and TSV (`coril/train.tsv`). Emits summary JSON + Markdown report with pass rates,
tier counts, rejection-reason breakdowns, and sample rejected entries.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.scorer import (
    Deduplicator,
    QualityConfig,
    assess_kashmiri_text,
    assess_lexicon_entry,
    assess_parallel_pair,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def audit_dataset(
    name: str,
    records: list[tuple[str | None, str]],
    *,
    mode: str = "mono",  # "mono" | "parallel"
    config: QualityConfig = QualityConfig(),
    max_samples: int = 5,
    dedup: bool = True,
) -> dict[str, Any]:
    """Run the Quality Gate over `(source_or_none, kashmiri_text)` tuples."""
    tiers: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    warnings: Counter[str] = Counter()
    dups: Counter[str] = Counter()
    samples: dict[str, list[dict[str, Any]]] = {}

    deduper = Deduplicator() if dedup else None
    total_mpw = 0.0
    total_words = 0
    total_marks = 0
    passed_unique = 0

    for src, ks in records:
        if mode == "parallel":
            res = assess_parallel_pair(src or "", ks, config=config)
        else:
            res = assess_kashmiri_text(ks, config=config)

        tiers[res.tier] += 1
        total_words += int(res.metrics.get("arabic_words", 0))
        total_marks += int(res.metrics.get("diacritic_marks", 0))
        total_mpw += float(res.metrics.get("marks_per_word", 0.0))

        for r in res.reasons:
            reasons[r] += 1
            if len(samples.setdefault(r, [])) < max_samples:
                samples[r].append({"text": ks[:140], "source": (src or "")[:100], "mpw": res.metrics.get("marks_per_word", 0)})
        for w in res.warnings:
            warnings[w.split(":")[0]] += 1

        if res.passed:
            if deduper is not None:
                dup = deduper.add(res.normalized)
                if dup is not None:
                    dups[dup] += 1
                    continue
            passed_unique += 1

    total = len(records)
    passed_total = tiers["gold"] + tiers["silver"]
    return {
        "name": name,
        "mode": mode,
        "total": total,
        "passed": passed_total,
        "passed_unique": passed_unique,
        "pass_rate_pct": round(100.0 * passed_total / total, 2) if total else 0.0,
        "tiers": dict(tiers),
        "duplicates_among_passed": dict(dups),
        "avg_marks_per_word": round(total_marks / total_words, 4) if total_words else 0.0,
        "mean_row_marks_per_word": round(total_mpw / total, 4) if total else 0.0,
        "arabic_words": total_words,
        "rejection_reasons": dict(reasons.most_common()),
        "warning_counts": dict(warnings.most_common()),
        "sample_rejections": samples,
    }


def audit_lexicon_file(path: Path, *, max_samples: int = 5) -> dict[str, Any]:
    obj = json.loads(path.read_text(encoding="utf-8"))
    entries = obj.get("entries", []) if isinstance(obj, dict) else obj
    tiers: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    warnings: Counter[str] = Counter()
    samples: dict[str, list[dict[str, Any]]] = {}
    total_words = 0
    total_marks = 0
    deduper = Deduplicator()
    dups: Counter[str] = Counter()
    passed_unique = 0

    for entry in entries:
        res = assess_lexicon_entry(entry, require_diacritics=True)
        tiers[res.tier] += 1
        total_words += int(res.metrics.get("arabic_words", 0))
        total_marks += int(res.metrics.get("diacritic_marks", 0))
        for r in res.reasons:
            reasons[r] += 1
            if len(samples.setdefault(r, [])) < max_samples:
                samples[r].append({"k": str(entry.get("k", ""))[:80], "e": str(entry.get("e", ""))[:100]})
        for w in res.warnings:
            warnings[w.split(":")[0]] += 1
        if res.passed:
            dup = deduper.add(f"{res.normalized}\t{entry.get('e', '')}")
            if dup is not None:
                dups[dup] += 1
            else:
                passed_unique += 1

    total = len(entries)
    passed_total = tiers["gold"] + tiers["silver"]
    return {
        "name": str(path.relative_to(REPO_ROOT)) if path.is_relative_to(REPO_ROOT) else path.name,
        "mode": "lexicon",
        "total": total,
        "passed": passed_total,
        "passed_unique": passed_unique,
        "pass_rate_pct": round(100.0 * passed_total / total, 2) if total else 0.0,
        "tiers": dict(tiers),
        "duplicates_among_passed": dict(dups),
        "avg_marks_per_word": round(total_marks / total_words, 4) if total_words else 0.0,
        "arabic_words": total_words,
        "rejection_reasons": dict(reasons.most_common()),
        "warning_counts": dict(warnings.most_common()),
        "sample_rejections": samples,
    }


def audit_default_repo_corpora(repo_root: Path = REPO_ROOT) -> list[dict[str, Any]]:
    """Audit all local Kashmiri datasets in the Cipher repository."""
    reports: list[dict[str, Any]] = []
    mono_cfg = QualityConfig(min_words=1, max_words=1500)
    para_cfg = QualityConfig(min_words=1, max_words=400)

    def add_jsonl_para(rel: str, src_key: str = "english", ks_key: str = "kashmiri") -> None:
        p = repo_root / rel
        if not p.is_file():
            return
        rows = _load_jsonl(p)
        pairs = [(str(r.get(src_key, "")), str(r.get(ks_key, ""))) for r in rows]
        reports.append(audit_dataset(rel, pairs, mode="parallel", config=para_cfg))

    def add_jsonl_mono(rel: str, ks_key: str = "kashmiri") -> None:
        p = repo_root / rel
        if not p.is_file():
            return
        rows = _load_jsonl(p)
        texts = [(None, str(r.get(ks_key, ""))) for r in rows]
        reports.append(audit_dataset(rel, texts, mode="mono", config=mono_cfg))

    # Gold & owner-reviewed parallel corpora
    add_jsonl_para("training-data/approved-parallel.jsonl")
    add_jsonl_para("training-data/combined-parallel.jsonl")
    add_jsonl_para("training-data/reviewed-parallel.jsonl")
    add_jsonl_para("training-data/reusable-language-memory/reviewed-pairs.jsonl")
    add_jsonl_para("training-data/hadith-corrections/approved-passages.jsonl")
    add_jsonl_para("training-data/seerah-chapter1-parallel-review.jsonl")

    # data/kashmiri merged file (kas_Arab subset)
    km = repo_root / "data/kashmiri/kashmiri-final-merged-training.jsonl"
    if km.is_file():
        rows = [r for r in _load_jsonl(km) if r.get("tgt_lang") == "kas_Arab"]
        reports.append(
            audit_dataset(
                "data/kashmiri/kashmiri-final-merged-training.jsonl (kas_Arab)",
                [(str(r.get("source", "")), str(r.get("target", ""))) for r in rows],
                mode="parallel",
                config=para_cfg,
            )
        )

    # Silver parallel corpora
    add_jsonl_para("training-data/opus-en-ks/train-silver.jsonl")
    add_jsonl_para("training-data/opus-en-ks/evaluation-silver.jsonl")
    add_jsonl_para("training-data/opus-sentence-review/approved-pairs.jsonl")

    # CoRIL Hi->Ks TSV
    coril = repo_root / "training-data/coril/train.tsv"
    if coril.is_file():
        pairs = []
        for line in coril.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                pairs.append((parts[0], parts[1]))
        reports.append(audit_dataset("training-data/coril/train.tsv", pairs, mode="parallel", config=para_cfg))

    # Monolingual corpora
    add_jsonl_mono("training-data/pali-wiki-monolingual.jsonl", ks_key="text")
    add_jsonl_mono("training-data/indic-wikipedia-kashmiri/articles.jsonl", ks_key="text")
    add_jsonl_para("training-data/ud-kashmiri-zaan/evaluation.jsonl")

    # assets/kashmiri-public-corpus.json split by source
    pub_path = repo_root / "assets/kashmiri-public-corpus.json"
    if pub_path.is_file():
        pub = json.loads(pub_path.read_text(encoding="utf-8"))
        by_src: dict[str, list[tuple[str | None, str]]] = {}
        for r in pub.get("records", []):
            src = str(r.get("source", "unknown"))
            txt = str(r.get("text", r.get("kashmiri", "")))
            by_src.setdefault(src, []).append((None, txt))
        for src, recs in sorted(by_src.items()):
            short = src.replace("https://", "").rstrip("/")
            reports.append(audit_dataset(f"assets/kashmiri-public-corpus.json [{short}]", recs, mode="mono", config=mono_cfg))

    # OCR JSON corpora
    ocr_cfg = QualityConfig(min_words=5, max_words=2000)
    quran = repo_root / "assets/kashmiri-quran-ocr.json"
    if quran.is_file():
        q = json.loads(quran.read_text(encoding="utf-8"))
        recs = [(None, str(r.get("kashmiriText", r.get("kashmiri", r.get("text", ""))))) for r in q.get("records", [])]
        reports.append(audit_dataset("assets/kashmiri-quran-ocr.json", recs, mode="mono", config=ocr_cfg))

    for rel in (
        "assets/kashmiri-school-textbooks-ocr.json",
        "assets/koul-book-ocr.json",
        "assets/kashir-dictionary-ocr.json",
    ):
        p = repo_root / rel
        if p.is_file():
            obj = json.loads(p.read_text(encoding="utf-8"))
            recs = [(None, str(pg.get("text", pg.get("rawText", "")))) for pg in obj.get("pages", [])]
            reports.append(audit_dataset(rel, recs, mode="mono", config=ocr_cfg))

    # server-data/lexicon.json
    lex = repo_root / "server-data/lexicon.json"
    if lex.is_file():
        reports.append(audit_lexicon_file(lex))

    return reports


def render_markdown_report(reports: list[dict[str, Any]]) -> str:
    lines = [
        "# Uqab 1.1 — Kashmiri Quality Gate Audit Report",
        "",
        "| Dataset | Mode | Total | Passed | Unique | Pass % | Gold | Silver | CPT-only | Reject | marks/word | Top Rejection Reasons |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in reports:
        t = r["tiers"]
        top_rej = ", ".join(f"`{k}` ({v})" for k, v in list(r["rejection_reasons"].items())[:4]) or "—"
        lines.append(
            f"| `{r['name']}` | {r['mode']} | {r['total']:,} | {r['passed']:,} | {r['passed_unique']:,} "
            f"| {r['pass_rate_pct']:.1f}% | {t.get('gold', 0):,} | {t.get('silver', 0):,} "
            f"| {t.get('cpt_only', 0):,} | {t.get('reject', 0):,} | {r['avg_marks_per_word']:.3f} | {top_rej} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Audit a single JSONL/TSV/lexicon JSON file instead of default repo sweep")
    parser.add_argument("--mode", choices=("mono", "parallel", "lexicon"), default="mono")
    parser.add_argument("--src-key", default="english")
    parser.add_argument("--ks-key", default="kashmiri")
    parser.add_argument("--output-json", type=Path, default=None)
    parser.add_argument("--output-md", type=Path, default=None)
    args = parser.parse_args()

    if args.input:
        if args.mode == "lexicon":
            reports = [audit_lexicon_file(args.input)]
        elif args.input.suffix == ".tsv":
            pairs = []
            for ln in args.input.read_text(encoding="utf-8", errors="replace").splitlines():
                cols = ln.split("\t")
                if len(cols) >= 2:
                    pairs.append((cols[0], cols[1]))
            reports = [audit_dataset(str(args.input), pairs, mode="parallel")]
        else:
            rows = _load_jsonl(args.input)
            if args.mode == "parallel":
                recs = [(str(r.get(args.src_key, "")), str(r.get(args.ks_key, ""))) for r in rows]
            else:
                recs = [(None, str(r.get(args.ks_key, r.get("text", "")))) for r in rows]
            reports = [audit_dataset(str(args.input), recs, mode=args.mode)]
    else:
        reports = audit_default_repo_corpora()

    md = render_markdown_report(reports)
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
