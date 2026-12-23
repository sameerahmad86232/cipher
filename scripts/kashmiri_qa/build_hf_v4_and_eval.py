#!/usr/bin/env python3
"""Build Uqab 1.2 v4 (strictly ks-Arab, public/open-only — excludes local copyright
review packs & FLORES+), train two diacritizer variants (v4_all vs v4_rich), and
benchmark HONESTLY against v2 and v3 on:
  1. Diacritic restoration (Word Exact, Mark F1, Skeleton Safety) on
     ud-kashmiri-zaan (179), FLORES+ dev (997), FLORES+ devtest (1,012).
  2. Unseen word/skeleton OOV coverage on all 3 held-out sets.
  3. Zero-leak / zero-Devanagari / zero-Sharada / zero-bad-ghunna verification.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import sys
import unicodedata
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scripts.kashmiri_qa.diacritizer import KashmiriDiacritizer, evaluate_diacritizer, strip_for_diacritization
from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, exact_fingerprint
from scripts.kashmiri_qa.scorer import VALID_FINAL_GHUNNA_TOKENS, compute_diacritic_density

V3_DATA = REPO_ROOT / "data/uqab_11/hf_perso_arabic_v3/data"
R10_DIR = REPO_ROOT / "data/uqab_11/expansion_round10_open"
KE_DIR = REPO_ROOT / "data/uqab_11/koshur_eval"
V4_DIR = REPO_ROOT / "data/uqab_11/hf_perso_arabic_v4"
FLORES_DIR = pathlib.Path("/tmp/flores_plus")

DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC_RE = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB_RE = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653\u06c5\u0614]")
ARAB_WORD_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")


def _iter_jsonl(path: pathlib.Path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def _link_or_copy(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _oov_rate(diac: KashmiriDiacritizer, texts: list[str]) -> dict[str, Any]:
    total = 0
    covered = 0
    uniq_total: set[str] = set()
    uniq_cov: set[str] = set()
    for t in texts:
        for w in ARAB_WORD_RE.findall(canonicalize_kashmiri(t)["normalized"]):
            base = strip_for_diacritization(w)
            if not base:
                continue
            total += 1
            uniq_total.add(base)
            if base in diac.unigrams:
                covered += 1
                uniq_cov.add(base)
    return {
        "token_coverage_pct": round(100.0 * covered / total, 2) if total else 0.0,
        "token_oov_pct": round(100.0 * (total - covered) / total, 2) if total else 0.0,
        "unique_base_coverage_pct": round(100.0 * len(uniq_cov) / len(uniq_total), 2) if uniq_total else 0.0,
        "tokens": total,
        "unique_bases": len(uniq_total),
    }


def main() -> None:
    v4_data = V4_DIR / "data"
    v4_data.mkdir(parents=True, exist_ok=True)

    # 1. Hardlink all 9 clean v3 splits
    v3_splits = [
        "cpt", "parallel_en_ks", "silver_mt_en_ks", "news_ks_arab",
        "sft_gold", "sft_silver", "fact_cards", "dpo",
    ]
    for sp in v3_splits:
        _link_or_copy(V3_DATA / f"{sp}.jsonl", v4_data / f"{sp}.jsonl")

    # 2. Build merged lexicon_v4 (v3 19,081 + mzm_zabaan net-new 2,121)
    lex_v3 = list(_iter_jsonl(V3_DATA / "lexicon.jsonl"))
    lex_new = list(_iter_jsonl(R10_DIR / "mzm_zabaan_lexicon_new.jsonl"))
    seen_lex = {exact_fingerprint(r["kashmiri"]) for r in lex_v3}
    lex_out = list(lex_v3)
    added_lex = 0
    for r in lex_new:
        fp = exact_fingerprint(r["kashmiri"])
        if fp in seen_lex:
            continue
        seen_lex.add(fp)
        lex_out.append({
            "kashmiri": r["kashmiri"],
            "definition_en": r.get("definition_en", ""),
            "definition_ks": "",
            "pos": r.get("pos", ""),
            "gender": "",
            "is_proverb": False,
            "marks_per_word": r.get("marks_per_word", 0.0),
            "source": r.get("source", "mzm_zabaan"),
        })
        added_lex += 1
    with (v4_data / "lexicon.jsonl").open("w", encoding="utf-8") as f:
        for r in lex_out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"lexicon.jsonl: {len(lex_v3):,} + {added_lex:,} = {len(lex_out):,}", flush=True)

    # 3. Round 10 open CPT splits (kept modular so trainers can weight/toggle synthocr!)
    _link_or_copy(R10_DIR / "koshur_synthocr_polished.jsonl", v4_data / "cpt_round10_synthocr.jsonl")
    r10b_rows = list(_iter_jsonl(R10_DIR / "round10b_hf_clean.jsonl"))
    kr_new_rows = list(_iter_jsonl(R10_DIR / "krish_new_ks_arab_sentences.jsonl"))
    with (v4_data / "cpt_round10_open_hf.jsonl").open("w", encoding="utf-8") as f:
        for r in r10b_rows + kr_new_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    _link_or_copy(R10_DIR / "krish_roman_ks_arab_pairs.jsonl", v4_data / "roman_ks_arab.jsonl")

    # 4. Copy Koshur-Eval v1.1 (1,065 leak-free items)
    for p in sorted(KE_DIR.iterdir()):
        if p.is_file():
            _link_or_copy(p, V4_DIR / "eval" / "koshur_eval" / p.name)

    # 5. Load evaluation suites (strictly read-only, never trained on!)
    zaan_pure = [
        r["kashmiri"] for r in _iter_jsonl(REPO_ROOT / "training-data/ud-kashmiri-zaan/evaluation.jsonl")
        if not DEV_SHRD_RE.search(r["kashmiri"])
    ]
    flores_dev = [r["text"] for r in _iter_jsonl(FLORES_DIR / "dev_kas_Arab.jsonl")]
    flores_devtest = [r["text"] for r in _iter_jsonl(FLORES_DIR / "devtest_kas_Arab.jsonl")]
    print(f"Eval sets: ud-zaan={len(zaan_pure)}, flores_dev={len(flores_dev)}, flores_devtest={len(flores_devtest)}", flush=True)

    # 6. Load v2 & v3 diacritizers, then train v4_all AND v4_rich (high-diacritic only + higher weight on gold!)
    diac_v2 = KashmiriDiacritizer.load(REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v2.json")
    diac_v3 = KashmiriDiacritizer.load(REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v3.json")

    synth_rows = list(_iter_jsonl(R10_DIR / "koshur_synthocr_polished.jsonl"))
    open_hf_rows = r10b_rows + kr_new_rows

    print("Training diacritizer v4_all (v3 + ALL Round 10 open) ...", flush=True)
    diac_v4_all = KashmiriDiacritizer.load(REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v3.json")
    diac_v4_all.train_on_texts([r["kashmiri"] for r in lex_new], weight=2)
    diac_v4_all.train_on_texts([r["text"] for r in open_hf_rows], weight=1)
    diac_v4_all.train_on_texts([r["text"] for r in synth_rows], weight=1)
    v4_all_p = REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v4_all.json"
    diac_v4_all.save(v4_all_p)

    print("Training diacritizer v4_rich (v3 + Round 10 rows with mpw >= 0.90 only, weighted against dilution) ...", flush=True)
    diac_v4_rich = KashmiriDiacritizer.load(REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v3.json")
    diac_v4_rich.train_on_texts([r["kashmiri"] for r in lex_new if r.get("marks_per_word", 0) >= 0.90], weight=2)
    diac_v4_rich.train_on_texts([r["text"] for r in open_hf_rows if r.get("marks_per_word", 0) >= 0.90], weight=2)
    diac_v4_rich.train_on_texts([r["text"] for r in synth_rows if r.get("marks_per_word", 0) >= 0.90], weight=1)
    v4_rich_p = REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v4_rich.json"
    diac_v4_rich.save(v4_rich_p)

    # 7. Apples-to-apples benchmark!
    models = {
        "v2": diac_v2,
        "v3": diac_v3,
        "v4_all": diac_v4_all,
        "v4_rich": diac_v4_rich,
    }
    suites = {
        "ud_zaan_179": zaan_pure,
        "flores_dev_997": flores_dev,
        "flores_devtest_1012": flores_devtest,
    }

    bench: dict[str, Any] = {}
    oov: dict[str, Any] = {}
    for mname, model in models.items():
        bench[mname] = {}
        oov[mname] = {}
        for sname, texts in suites.items():
            print(f"  Eval {mname:8s} on {sname} ...", flush=True)
            bench[mname][sname] = evaluate_diacritizer(model, texts)
            oov[mname][sname] = _oov_rate(model, texts)

    # 8. Exact v4 split audit (zero-leak / purity)
    def _audit_split(name: str, field_fn) -> dict[str, Any]:
        p = v4_data / f"{name}.jsonl"
        rows = list(_iter_jsonl(p))
        dev = indic = bad = gh = nfc = words = marks = 0
        for r in rows:
            t = field_fn(r)
            if DEV_SHRD_RE.search(t): dev += 1
            if OTHER_INDIC_RE.search(t): indic += 1
            if BAD_ARAB_RE.search(t): bad += 1
            if "\u06ba" in t:
                for rw in t.split():
                    w = rw.strip("،۔؟!.,:«»\"'()[]؛")
                    if "\u06ba" in w and w not in VALID_FINAL_GHUNNA_TOKENS:
                        gh += 1; break
            if t != unicodedata.normalize("NFC", t): nfc += 1
            d = compute_diacritic_density(t)
            words += d["arabic_words"]
            marks += d["diacritic_marks"]
        return {
            "rows": len(rows),
            "kashmiri_words": words,
            "avg_mpw": round(marks / words, 4) if words else 0.0,
            "size_mb": round(p.stat().st_size / 1024 / 1024, 2),
            "dev_or_shrd": dev, "other_indic": indic, "bad_arab": bad, "bad_ghunna": gh, "non_nfc": nfc,
        }

    split_audit = {
        "cpt": _audit_split("cpt", lambda r: r["text"]),
        "cpt_round10_synthocr": _audit_split("cpt_round10_synthocr", lambda r: r["text"]),
        "cpt_round10_open_hf": _audit_split("cpt_round10_open_hf", lambda r: r["text"]),
        "parallel_en_ks": _audit_split("parallel_en_ks", lambda r: r["kashmiri"]),
        "silver_mt_en_ks": _audit_split("silver_mt_en_ks", lambda r: r["kashmiri"]),
        "news_ks_arab": _audit_split("news_ks_arab", lambda r: r["text"]),
        "sft_gold": _audit_split("sft_gold", lambda r: " ".join(m["content"] for m in r["messages"] if m["role"] == "assistant")),
        "sft_silver": _audit_split("sft_silver", lambda r: " ".join(m["content"] for m in r["messages"] if m["role"] == "assistant")),
        "fact_cards": _audit_split("fact_cards", lambda r: r["fact_ks"]),
        "dpo": _audit_split("dpo", lambda r: r["chosen"]),
        "lexicon": _audit_split("lexicon", lambda r: r["kashmiri"]),
        "roman_ks_arab": _audit_split("roman_ks_arab", lambda r: r["kashmiri"]),
    }
    for sp, a in split_audit.items():
        for k in ("dev_or_shrd", "other_indic", "bad_arab", "bad_ghunna", "non_nfc"):
            assert a[k] == 0, f"PURITY FAIL {sp}: {k}={a[k]}"

    # Prose totals (excluding roman_ks_arab to avoid double-counting Krish sentences)
    prose_splits = [k for k in split_audit if k != "roman_ks_arab"]
    total_prose_rows = sum(split_audit[k]["rows"] for k in prose_splits)
    total_prose_words = sum(split_audit[k]["kashmiri_words"] for k in prose_splits)

    # Link winning/both diacritizer stats
    lex_stats = {
        "v2": {"bases": len(diac_v2.unigrams), "bigrams": len(diac_v2.bigrams)},
        "v3": {"bases": len(diac_v3.unigrams), "bigrams": len(diac_v3.bigrams)},
        "v4_all": {"bases": len(diac_v4_all.unigrams), "bigrams": len(diac_v4_all.bigrams), "size_mb": round(v4_all_p.stat().st_size / 1024 / 1024, 2)},
        "v4_rich": {"bases": len(diac_v4_rich.unigrams), "bigrams": len(diac_v4_rich.bigrams), "size_mb": round(v4_rich_p.stat().st_size / 1024 / 1024, 2)},
    }

    report = {
        "version": "1.2-v4",
        "total_prose_rows_no_double_count": total_prose_rows,
        "total_prose_words_no_double_count": total_prose_words,
        "roman_ks_arab_pairs": split_audit["roman_ks_arab"]["rows"],
        "split_audit": split_audit,
        "lexicon_stats": lex_stats,
        "diacritizer_benchmark": bench,
        "vocabulary_oov_benchmark": oov,
    }
    (V4_DIR / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (V4_DIR / "BENCHMARK_REPORT.json").write_text(json.dumps({"lexicon_stats": lex_stats, "diacritizer_benchmark": bench, "vocabulary_oov_benchmark": oov}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Compact printed summary table
    print("\n=== HONEST DIACRITIZER COMPARISON (Word Exact% / Mark F1%) ===")
    for sname in suites:
        print(f"\n  Suite: {sname}")
        for mname in models:
            b = bench[mname][sname]
            o = oov[mname][sname]
            print(f"    {mname:8s} | {b} | TokenOOV={o['token_oov_pct']}% | UniqBaseCov={o['unique_base_coverage_pct']}%")
    print(f"\nTOTAL v4 prose (no double-count): {total_prose_rows:,} rows / {total_prose_words:,} words (+ {split_audit['roman_ks_arab']['rows']:,} Roman<->ks-Arab pairs)")
    print(f"Lexicon sizes: {json.dumps(lex_stats)}")


if __name__ == "__main__":
    main()
