#!/usr/bin/env python3
"""Koshur-Eval v1.0: Standardized, leak-free Kashmiri NLP evaluation benchmark & leaderboard scorer.

Covers the core tasks shared across Sameer's Kashmiri stack (`uqab-0.1`/`uqab-1.1`,
`it2-1b`, `nllb-3.3b`, and `Whisper v7`):
  1. `en_to_ks_ud_zaan`: 180 human-verified English -> Kashmiri (ks-Arab) translation pairs
  2. `ks_to_en_ud_zaan`: 180 human-verified Kashmiri (ks-Arab) -> English translation pairs
  3. `en_to_ks_opus_eval`: QA-filtered held-out OPUS En -> Ks subset (zero Devanagari/Urdu/markup)
  4. `grammar_honorifics_culture`: Held-out native probes (V2/ergative grammar, gender/number
     agreement, honorifics, cultural context, core vocabulary, and honesty/refusal)
  5. `diacritic_restoration`: Unvocalized -> vocalized Perso-Arabic Kashmiri (ud-zaan held-out)
  6. `asr_wer_ref`: Canonicalized reference transcripts ready to score Whisper v7 outputs
     with Kashmiri-normalized WER & CER (so spelling/Unicode variants don't distort WER)

Usage:
  python3 scripts/kashmiri_qa/koshur_eval.py build --out-dir data/uqab_11/koshur_eval
  python3 scripts/kashmiri_qa/koshur_eval.py baselines --bench-dir data/uqab_11/koshur_eval
  python3 scripts/kashmiri_qa/koshur_eval.py score --bench-dir data/uqab_11/koshur_eval \
      --task en_to_ks_ud_zaan --preds uqab01=preds_uqab01.jsonl it2=preds_it2.jsonl
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.diacritizer import KashmiriDiacritizer, evaluate_diacritizer
from scripts.kashmiri_qa.eval_harness import score_translation_metrics
from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, strip_diacritics_for_dedup
from scripts.kashmiri_qa.scorer import (
    QualityConfig,
    assess_kashmiri_text,
    compute_diacritic_density,
    detect_script_purity,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BENCH_DIR = REPO_ROOT / "data" / "uqab_11" / "koshur_eval"

_PUNCT_STRIP_RE = re.compile(r"[۔،؟!.,:;\"'«»()\[\]{}—–\-]+")


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _edit_distance(seq_a: list[str] | str, seq_b: list[str] | str) -> int:
    m, n = len(seq_a), len(seq_b)
    if m == 0:
        return n
    if n == 0:
        return m
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        ai = seq_a[i - 1]
        for j in range(1, n + 1):
            cur = dp[j]
            cost = 0 if ai == seq_b[j - 1] else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = cur
    return dp[n]


def compute_wer_cer(
    predictions: list[str],
    references: list[str],
    *,
    normalize_ks: bool = True,
    strip_marks: bool = False,
) -> dict[str, float]:
    """Compute corpus-level WER and CER with optional Kashmiri r12a canonicalization."""
    if len(predictions) != len(references):
        raise ValueError(f"Length mismatch: {len(predictions)} predictions vs {len(references)} references")
    word_ed = word_ref = 0
    char_ed = char_ref = 0
    for pred, ref in zip(predictions, references):
        p = str(pred or "")
        r = str(ref or "")
        if normalize_ks:
            p = canonicalize_kashmiri(p)["normalized"]
            r = canonicalize_kashmiri(r)["normalized"]
        if strip_marks:
            p = strip_diacritics_for_dedup(p)
            r = strip_diacritics_for_dedup(r)
        p_clean = re.sub(r"\s+", " ", _PUNCT_STRIP_RE.sub(" ", p)).strip()
        r_clean = re.sub(r"\s+", " ", _PUNCT_STRIP_RE.sub(" ", r)).strip()
        pw = p_clean.split()
        rw = r_clean.split()
        word_ed += _edit_distance(pw, rw)
        word_ref += len(rw)
        char_ed += _edit_distance(p_clean, r_clean)
        char_ref += len(r_clean)
    return {
        "wer_pct": round(100.0 * word_ed / word_ref, 2) if word_ref else 0.0,
        "cer_pct": round(100.0 * char_ed / char_ref, 2) if char_ref else 0.0,
        "ref_words": word_ref,
        "ref_chars": char_ref,
    }


def _build_card(manifest: dict[str, Any]) -> str:
    counts = manifest["counts"]
    lines = [
        "---",
        "language:",
        "- ks",
        "- en",
        "language_bcp47:",
        "- ks-Arab",
        "license:",
        "- cc-by-sa-4.0",
        "pretty_name: Koshur-Eval v1.0 (Perso-Arabic Kashmiri)",
        "size_categories:",
        "- n<1K",
        "task_categories:",
        "- translation",
        "- text-generation",
        "- automatic-speech-recognition",
        "tags:",
        "- kashmiri",
        "- koshur",
        "- ks-arab",
        "- perso-arabic",
        "- benchmark",
        "- evaluation",
        "- diacritics",
        "- low-resource",
        "configs:",
        "- config_name: en_to_ks_ud_zaan",
        "  data_files:",
        "  - split: test",
        "    path: en_to_ks_ud_zaan.jsonl",
        "- config_name: ks_to_en_ud_zaan",
        "  data_files:",
        "  - split: test",
        "    path: ks_to_en_ud_zaan.jsonl",
        "- config_name: en_to_ks_opus_eval",
        "  data_files:",
        "  - split: test",
        "    path: en_to_ks_opus_eval.jsonl",
        "- config_name: grammar_honorifics_culture",
        "  data_files:",
        "  - split: test",
        "    path: grammar_honorifics_culture.jsonl",
        "- config_name: diacritic_restoration",
        "  data_files:",
        "  - split: test",
        "    path: diacritic_restoration.jsonl",
        "- config_name: asr_wer_ref",
        "  data_files:",
        "  - split: test",
        "    path: asr_wer_ref.jsonl",
        "---",
        "",
        "# Koshur-Eval v1.0 (Standardized Kashmiri Perso-Arabic Benchmark)",
        "",
        "Leak-free evaluation suite designed to compare Kashmiri models (`uqab-0.1`, `uqab-1.1`, `it2-1b`, `nllb-3.3b`, `Whisper v7`) on identical held-out references using **r12a v32 Perso-Arabic Kashmiri (`ks-Arab`)** normalization — **0 Devanagari and 0 Sharada characters** across all task files.",
        "",
        "## Benchmark Tasks",
        "",
        "| Config / File | Samples | Metric(s) | Provenance |",
        "| --- | ---: | --- | --- |",
        f"| `en_to_ks_ud_zaan.jsonl` | {counts['en_to_ks_ud_zaan']} | `chrF++`, `BLEU`, Script Purity, Marks/Word | `training-data/ud-kashmiri-zaan/evaluation.jsonl` (human-verified) |",
        f"| `ks_to_en_ud_zaan.jsonl` | {counts['ks_to_en_ud_zaan']} | `chrF++`, `BLEU` | `training-data/ud-kashmiri-zaan/evaluation.jsonl` (human-verified) |",
        f"| `en_to_ks_opus_eval.jsonl` | {counts['en_to_ks_opus_eval']} | `chrF++`, `BLEU`, Script Purity, Marks/Word | QA-filtered held-out `training-data/opus-en-ks/evaluation-silver.jsonl` |",
        f"| `grammar_honorifics_culture.jsonl` | {counts['grammar_honorifics_culture']} | Probe Pass Rate, Script Purity, Marks/Word | `heldout_probes.jsonl` + `kashmiri_native_bench.jsonl` + `user-reviewed-heldout-grammar.json` |",
        f"| `diacritic_restoration.jsonl` | {counts['diacritic_restoration']} | Word Exact, Mark P/R/F1, Skeleton Safety | Stripped -> vocalized `ud-kashmiri-zaan/evaluation.jsonl` |",
        f"| `asr_wer_ref.jsonl` | {counts['asr_wer_ref']} | Canonical & Skeletal `WER` / `CER` | `ud-kashmiri-zaan/evaluation.jsonl` reference utterances (ready for Whisper v7) |",
        "",
        f"**Total task items:** **{sum(counts.values()):,}** (disjoint from `Sameer0313/uqab-11-kashmiri-perso-arabic` training splits).",
        "",
        "## Usage",
        "",
        "```python",
        "from datasets import load_dataset",
        "",
        'en_ks = load_dataset("Sameer0313/koshur-eval-v1-ks-arab", "en_to_ks_ud_zaan", split="test")',
        'diac = load_dataset("Sameer0313/koshur-eval-v1-ks-arab", "diacritic_restoration", split="test")',
        'probes = load_dataset("Sameer0313/koshur-eval-v1-ks-arab", "grammar_honorifics_culture", split="test")',
        "```",
        "",
        "## Honesty Note",
        "",
        "- Only **actually measured baselines** (local lexicon+bigram diacritizer and unvocalized baseline) are included in `baselines.json`. No external model scores (`uqab-0.1`, `it2-1b`, `nllb-3.3b`, `Whisper v7`) are fabricated — run `koshur_eval.py score` with each model's real predictions JSONL to populate the leaderboard.",
    ]
    return "\n".join(lines) + "\n"


def build_benchmark(out_dir: Path = DEFAULT_BENCH_DIR, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    zaan_rows = _iter_jsonl(repo_root / "training-data/ud-kashmiri-zaan/evaluation.jsonl")
    opus_rows = _iter_jsonl(repo_root / "training-data/opus-en-ks/evaluation-silver.jsonl")

    en_to_ks_zaan: list[dict[str, Any]] = []
    ks_to_en_zaan: list[dict[str, Any]] = []
    diac_rows: list[dict[str, Any]] = []
    asr_rows: list[dict[str, Any]] = []

    dev_shrd_re = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
    zaan_skipped_non_arab = 0
    for i, r in enumerate(zaan_rows):
        en = str(r.get("english", "")).strip()
        ks = canonicalize_kashmiri(str(r.get("kashmiri", "")).strip())["normalized"]
        rid = str(r.get("id") or f"zaan-{i:04d}")
        if not en or not ks:
            continue
        if dev_shrd_re.search(ks) or dev_shrd_re.search(en):
            zaan_skipped_non_arab += 1
            continue
        en_to_ks_zaan.append({
            "id": rid,
            "task": "en_to_ks",
            "source_text": en,
            "reference": ks,
            "transliteration": str(r.get("transliteration") or ""),
            "split": "eval",
            "origin": "ud-kashmiri-zaan",
        })
        ks_to_en_zaan.append({
            "id": rid,
            "task": "ks_to_en",
            "source_text": ks,
            "reference": en,
            "split": "eval",
            "origin": "ud-kashmiri-zaan",
        })
        stripped = strip_diacritics_for_dedup(ks)
        # Keep realistic Perso-Arabic unvocalized spelling (preserve spaces & word order, strip combining marks only)
        unvoc = re.sub(r"[\u064b-\u065f\u0670]", "", ks)
        diac_rows.append({
            "id": rid,
            "task": "diacritic_restoration",
            "source_text": unvoc,
            "reference": ks,
            "skeletal_ref": stripped,
            "origin": "ud-kashmiri-zaan",
        })
        asr_rows.append({
            "id": rid,
            "task": "asr_wer",
            "reference": ks,
            "reference_unvocalized": unvoc,
            "english_gloss": en,
            "origin": "ud-kashmiri-zaan",
        })

    # Filter OPUS held-out eval strictly for clean Perso-Arabic Kashmiri (no Devanagari/Urdu drift/placeholders)
    opus_clean: list[dict[str, Any]] = []
    opus_rejected = Counter()
    for i, r in enumerate(opus_rows):
        en = str(r.get("english", "")).strip()
        ks_raw = str(r.get("kashmiri", "")).strip()
        if not en or not ks_raw:
            opus_rejected["empty"] += 1
            continue
        if dev_shrd_re.search(en) or dev_shrd_re.search(ks_raw):
            opus_rejected["devanagari_or_sharada"] += 1
            continue
        qa = assess_kashmiri_text(ks_raw, QualityConfig(min_words=2))
        if not qa.passed:
            opus_rejected[qa.reasons[0] if qa.reasons else "qa_reject"] += 1
            continue
        opus_clean.append({
            "id": f"opus-eval-{i:04d}",
            "task": "en_to_ks",
            "source_text": en,
            "reference": qa.normalized,
            "marks_per_word": qa.metrics.get("marks_per_word", 0.0),
            "tier": qa.tier,
            "origin": "opus-en-ks/evaluation-silver",
        })

    # Native grammar, honorifics, cultural, vocabulary & honesty probes (strictly 0 Devanagari/Sharada)
    probes: list[dict[str, Any]] = []
    probes_skipped_non_arab = 0
    for p_path, origin in [
        (repo_root / "data/uqab_11/heldout_probes.jsonl", "uqab11_heldout_probes"),
        (repo_root / "data/uqab_11/kashmiri_native_bench.jsonl", "kashmiri_native_bench"),
    ]:
        for r in _iter_jsonl(p_path):
            prompt = str(r.get("prompt") or "")
            exp = [str(x) for x in (r.get("expected_any") or []) if not dev_shrd_re.search(str(x))]
            forb = [str(x) for x in (r.get("forbidden_any") or []) if not dev_shrd_re.search(str(x))]
            if dev_shrd_re.search(prompt) or not exp:
                probes_skipped_non_arab += 1
                continue
            probes.append({
                "id": str(r.get("id") or f"{origin}-{len(probes)}"),
                "category": str(r.get("category") or "general"),
                "prompt": prompt,
                "expected_any": exp,
                "forbidden_any": forb,
                "origin": origin,
            })

    held_gram_path = repo_root / "training-data/user-reviewed-heldout-grammar.json"
    if held_gram_path.exists():
        hg = json.loads(held_gram_path.read_text(encoding="utf-8"))
        for idx, rec in enumerate(hg.get("records") or []):
            if not isinstance(rec, dict):
                continue
            prompt = str(rec.get("english") or rec.get("prompt") or rec.get("roman") or "").strip()
            ref_ks = canonicalize_kashmiri(str(rec.get("kashmiri") or rec.get("target") or "").strip())["normalized"]
            if prompt and ref_ks and not dev_shrd_re.search(prompt) and not dev_shrd_re.search(ref_ks):
                probes.append({
                    "id": f"heldout-gram-{idx:02d}",
                    "category": "owner_reviewed_grammar",
                    "prompt": f"Translate into Kashmiri: {prompt}",
                    "expected_any": [ref_ks],
                    "forbidden_any": [],
                    "origin": "user-reviewed-heldout-grammar",
                })

    _write_jsonl(out_dir / "en_to_ks_ud_zaan.jsonl", en_to_ks_zaan)
    _write_jsonl(out_dir / "ks_to_en_ud_zaan.jsonl", ks_to_en_zaan)
    _write_jsonl(out_dir / "en_to_ks_opus_eval.jsonl", opus_clean)
    _write_jsonl(out_dir / "grammar_honorifics_culture.jsonl", probes)
    _write_jsonl(out_dir / "diacritic_restoration.jsonl", diac_rows)
    _write_jsonl(out_dir / "asr_wer_ref.jsonl", asr_rows)

    # Hard check: 0 Devanagari & 0 Sharada across every exported task file
    dev_hits = 0
    for fn in ("en_to_ks_ud_zaan.jsonl", "ks_to_en_ud_zaan.jsonl", "en_to_ks_opus_eval.jsonl", "grammar_honorifics_culture.jsonl", "diacritic_restoration.jsonl", "asr_wer_ref.jsonl"):
        if dev_shrd_re.search((out_dir / fn).read_text(encoding="utf-8")):
            raise RuntimeError(f"Devanagari/Sharada leaked into {fn}")

    counts = {
        "en_to_ks_ud_zaan": len(en_to_ks_zaan),
        "ks_to_en_ud_zaan": len(ks_to_en_zaan),
        "en_to_ks_opus_eval": len(opus_clean),
        "grammar_honorifics_culture": len(probes),
        "diacritic_restoration": len(diac_rows),
        "asr_wer_ref": len(asr_rows),
    }
    manifest = {
        "name": "Koshur-Eval",
        "version": "1.0",
        "script": "ks-Arab (strictly Perso-Arabic Kashmiri, r12a v32; 0 Devanagari/Sharada)",
        "devanagari_or_sharada_hits": dev_hits,
        "zaan_skipped_non_perso_arabic": zaan_skipped_non_arab,
        "probes_skipped_non_perso_arabic": probes_skipped_non_arab,
        "counts": counts,
        "total_items": sum(counts.values()),
        "opus_eval_rejected": dict(opus_rejected.most_common()),
        "probe_categories": dict(Counter(p["category"] for p in probes)),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "README.md").write_text(_build_card(manifest), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def run_baselines(bench_dir: Path = DEFAULT_BENCH_DIR, model_path: Path | None = None) -> dict[str, Any]:
    diac_rows = _iter_jsonl(bench_dir / "diacritic_restoration.jsonl")
    gold_sents = [r["reference"] for r in diac_rows]
    unvoc_sents = [r["source_text"] for r in diac_rows]

    # Baseline 1: Unvocalized input (no diacritic restoration)
    unvoc_wer = compute_wer_cer(unvoc_sents, gold_sents, normalize_ks=True, strip_marks=False)
    unvoc_skel_wer = compute_wer_cer(unvoc_sents, gold_sents, normalize_ks=True, strip_marks=True)
    unvoc_mt = score_translation_metrics(unvoc_sents, gold_sents)

    # Baseline 2: Local skeleton-safe lexicon+bigram diacritizer
    mpath = model_path or (REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon.json")
    diac = KashmiriDiacritizer.load(mpath) if mpath.exists() else KashmiriDiacritizer()
    if not mpath.exists():
        diac.load_default_repo_corpora()
    diac_metrics = evaluate_diacritizer(diac, gold_sents)
    restored_sents = [diac.restore(s)["restored"] for s in unvoc_sents]
    restored_wer = compute_wer_cer(restored_sents, gold_sents, normalize_ks=True, strip_marks=False)
    restored_mt = score_translation_metrics(restored_sents, gold_sents)

    # Reference ceiling sanity check (gold vs gold)
    gold_density = [compute_diacritic_density(s)["marks_per_word"] for s in gold_sents]
    gold_pure = sum(
        1
        for s in gold_sents
        if detect_script_purity(s)["devanagari_count"] == 0
        and detect_script_purity(s)["other_indic_count"] == 0
        and detect_script_purity(s)["hard_urdu_char_count"] == 0
    )

    result = {
        "benchmark": "Koshur-Eval v1.0",
        "ud_zaan_reference_stats": {
            "sentences": len(gold_sents),
            "avg_marks_per_word": round(sum(gold_density) / len(gold_density), 3) if gold_density else 0.0,
            "pure_perso_arabic_pct": round(100.0 * gold_pure / len(gold_sents), 2) if gold_sents else 0.0,
        },
        "baselines": {
            "unvocalized_input": {
                "chrf_pp": unvoc_mt.get("chrf_pp"),
                "bleu": unvoc_mt.get("bleu"),
                "wer_canonical_pct": unvoc_wer["wer_pct"],
                "cer_canonical_pct": unvoc_wer["cer_pct"],
                "wer_skeletal_pct": unvoc_skel_wer["wer_pct"],
            },
            "lexicon_bigram_diacritizer": {
                **diac_metrics,
                "chrf_pp": restored_mt.get("chrf_pp"),
                "bleu": restored_mt.get("bleu"),
                "wer_canonical_pct": restored_wer["wer_pct"],
                "cer_canonical_pct": restored_wer["cer_pct"],
            },
        },
    }
    (bench_dir / "baselines.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def score_models(bench_dir: Path, task: str, pred_specs: list[str], out_md: Path | None = None) -> dict[str, Any]:
    task_file = bench_dir / f"{task}.jsonl"
    if not task_file.exists():
        raise FileNotFoundError(f"Task file not found: {task_file}")
    refs_rows = _iter_jsonl(task_file)
    by_id = {str(r["id"]): r for r in refs_rows}

    board: list[dict[str, Any]] = []
    for spec in pred_specs:
        name, _, p_str = spec.partition("=")
        if not p_str:
            raise ValueError(f"Expected model=path.jsonl, got {spec!r}")
        pred_rows = _iter_jsonl(Path(p_str))
        preds_by_id = {str(r.get("id", i)): str(r.get("prediction") or r.get("output") or r.get("text") or "") for i, r in enumerate(pred_rows)}
        ids = [rid for rid in by_id if rid in preds_by_id]
        preds = [preds_by_id[rid] for rid in ids]
        refs = [str(by_id[rid]["reference"]) for rid in ids]
        row: dict[str, Any] = {"model": name, "n": len(ids)}
        if task in {"en_to_ks_ud_zaan", "ks_to_en_ud_zaan", "en_to_ks_opus_eval"}:
            mt = score_translation_metrics(preds, refs)
            row["chrf_pp"] = mt.get("chrf_pp")
            row["bleu"] = mt.get("bleu")
            if task != "ks_to_en_ud_zaan":
                dens = [compute_diacritic_density(p)["marks_per_word"] for p in preds]
                pure = sum(1 for p in preds if detect_script_purity(p)["devanagari_count"] == 0 and detect_script_purity(p)["other_indic_count"] == 0)
                row["marks_per_word"] = round(sum(dens) / len(dens), 3) if dens else 0.0
                row["script_purity_pct"] = round(100.0 * pure / len(preds), 2) if preds else 0.0
        elif task == "asr_wer_ref":
            row.update(compute_wer_cer(preds, refs, normalize_ks=True, strip_marks=False))
            skel = compute_wer_cer(preds, refs, normalize_ks=True, strip_marks=True)
            row["wer_skeletal_pct"] = skel["wer_pct"]
        elif task == "diacritic_restoration":
            # Evaluate predictions directly against gold references
            exact = sum(1 for p, r in zip(preds, refs) if canonicalize_kashmiri(p)["normalized"] == canonicalize_kashmiri(r)["normalized"])
            wc = compute_wer_cer(preds, refs, normalize_ks=True, strip_marks=False)
            row["sent_exact_pct"] = round(100.0 * exact / len(ids), 2) if ids else 0.0
            row["wer_pct"] = wc["wer_pct"]
            row["cer_pct"] = wc["cer_pct"]
        board.append(row)

    payload = {"task": task, "leaderboard": board}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if out_md and board:
        cols = list(board[0].keys())
        lines = [f"# Koshur-Eval Leaderboard — `{task}`", "", "| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
        for r in board:
            lines.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--out-dir", type=Path, default=DEFAULT_BENCH_DIR)
    p_base = sub.add_parser("baselines")
    p_base.add_argument("--bench-dir", type=Path, default=DEFAULT_BENCH_DIR)
    p_base.add_argument("--model", type=Path, default=None)
    p_score = sub.add_parser("score")
    p_score.add_argument("--bench-dir", type=Path, default=DEFAULT_BENCH_DIR)
    p_score.add_argument("--task", required=True)
    p_score.add_argument("--preds", nargs="+", required=True, help="Pairs of model_name=preds.jsonl")
    p_score.add_argument("--out-md", type=Path, default=None)
    args = parser.parse_args()

    if args.cmd == "build":
        build_benchmark(out_dir=args.out_dir)
    elif args.cmd == "baselines":
        run_baselines(bench_dir=args.bench_dir, model_path=args.model)
    elif args.cmd == "score":
        score_models(bench_dir=args.bench_dir, task=args.task, pred_specs=args.preds, out_md=args.out_md)


if __name__ == "__main__":
    main()
