"""Strictly r12a-filter and deduplicate ai4bharat/BPCC (kas_Arab) EN<->KS parallel splits:
- bpcc_seed_latest_kas_Arab.tsv  -> bpcc_seed_human_en_ks.jsonl     (highest priority: human-verified!)
- daily_kas_Arab.tsv             -> bpcc_daily_conv_en_ks.jsonl     (everyday conversational!)
- wiki_kas_Arab.tsv              -> bpcc_wiki_en_ks.jsonl           (human Wikipedia parallel!)
- nllb_seed_kas_Arab.tsv         -> (deduped against oldi_seed & Round 3; merged into wiki/seed if genuinely new)
- nllb_filtered_kas_Arab.tsv     -> bpcc_nllb_filtered_silver.jsonl (LaBSE-filtered mined pairs, kept separate as silver_mined!)

Strictly blocks ANY overlap with:
- Sameer0313/uqab-11-kashmiri-perso-arabic (52,508 rows)
- nawabhussain/Kashmiri-Language-Corpus (47,344 rows)
- injilashah/Kashmiri-language-text-dataset
- Round 3 & Round 5 new corpora
- ALL eval sets (koshur-eval-v1-ks-arab, cipher eval sets, FLORES-200 kas_Arab dev+devtest)
"""

from __future__ import annotations

import csv
import json
import os
import random
import re
import sys
import unicodedata
from collections import Counter

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from ks_validator import (
    ExclusionIndex,
    dedup_key,
    exact_key,
    is_clean_ks_arab,
    normalize_ks_text,
    summarize_file,
)

RAW_BPCC = "/home/antigravity/scratch/raw/bpcc"
EXC_DIR = "/home/antigravity/scratch/exclusions"
OUT_DIR = os.path.join(REPO, "data", "uqab_11", "expansion_round7_bpcc")

csv.field_size_limit(10_000_000)


def load_all_exclusions() -> ExclusionIndex:
    exc = ExclusionIndex()
    exc.load_exclusions(EXC_DIR)
    # Also exclude Round 3 & Round 5 new Kashmiri texts so Round 7 is 100% genuinely NEW!
    extra = [
        ("data/uqab_11/expansion_round3/parallel_new_en_ks.jsonl", "kashmiri"),
        ("data/uqab_11/expansion_round3/cpt_new_ks_arab.jsonl", "text"),
        ("data/uqab_11/expansion_round5/meta_wikimedia_ks_arab.jsonl", "text"),
        ("data/uqab_11/expansion_round5/vikaspedia_ks_arab_cached.jsonl", "text"),
    ]
    for rel, key in extra:
        p = os.path.join(REPO, rel)
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    exc.add_train_text(r.get(key, ""), rel)
    return exc


def process_tsv(
    tsv_path: str,
    source_name: str,
    license_str: str,
    default_tier: str,
    exc: ExclusionIndex,
    seen_e: set[str],
    seen_s: set[str],
    rejects: Counter,
    min_words: int = 3,
    min_mpw: float = 0.0,
) -> list[dict]:
    rows = []
    if not os.path.exists(tsv_path):
        return rows
    with open(tsv_path, encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for r in reader:
            en = unicodedata.normalize("NFC", (r.get("src") or "").strip())
            ks_raw = (r.get("tgt") or "").strip()
            if not en or not ks_raw:
                rejects[f"{source_name}:empty"] += 1
                continue
            # Basic English sanity check (avoid swapped columns)
            if not re.search(r"[A-Za-z]{2,}", en):
                rejects[f"{source_name}:bad_en"] += 1
                continue
            # Strict Kashmiri length/script/orthography validation
            ks = normalize_ks_text(ks_raw)
            ok, reason, audit = is_clean_ks_arab(
                ks,
                min_words=min_words,
                min_marks_per_word=min_mpw,
                max_latin_ratio=0.10,
                reject_urdu_hits=2,
            )
            if not ok:
                rejects[f"{source_name}:{reason}"] += 1
                continue
            # Ratio sanity check to reject wildly misaligned pairs
            en_words = len(en.split())
            ks_words = audit["word_count"]
            if en_words >= 4 and ks_words >= 4:
                ratio = ks_words / en_words
                if ratio < 0.35 or ratio > 3.2:
                    rejects[f"{source_name}:length_mismatch"] += 1
                    continue
            ov = exc.check_overlap(ks)
            if ov:
                rejects[f"{source_name}:overlap_{ov}"] += 1
                continue
            ek, sk = exact_key(ks), dedup_key(ks)
            if ek in seen_e or sk in seen_s:
                rejects[f"{source_name}:dup_internal"] += 1
                continue
            seen_e.add(ek)
            seen_s.add(sk)
            tier = default_tier
            if default_tier == "human" and audit["marks_per_word"] >= 0.8:
                tier = "gold"
            elif default_tier == "human":
                tier = "silver_human"
            rows.append({
                "english": en,
                "kashmiri": ks,
                "word_count": ks_words,
                "marks_per_word": audit["marks_per_word"],
                "tier": tier,
                "source": source_name,
                "source_url": "https://huggingface.co/datasets/ai4bharat/BPCC",
                "license": license_str,
            })
    return rows


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Loading full ExclusionIndex (uqab_v1 + nawabhussain + injilashah + Rounds 3/5 + ALL evals + FLORES-200)...")
    exc = load_all_exclusions()
    print(f"ExclusionIndex ready: train_exact={len(exc.train_exact):,}, eval_ngrams={len(exc.eval_ngrams):,}")

    seen_e: set[str] = set()
    seen_s: set[str] = set()
    rejects: Counter = Counter()

    # Priority order: human-verified seed -> daily conversational -> wiki -> nllb_seed -> nllb_filtered (separate silver file!)
    seed_rows = process_tsv(
        os.path.join(RAW_BPCC, "bpcc_seed_latest_kas_Arab.tsv"),
        "ai4bharat/BPCC:bpcc-seed-latest", "CC-BY-4.0 / CC0-1.0 (AI4Bharat BPCC)", "human",
        exc, seen_e, seen_s, rejects, min_words=3, min_mpw=0.0,
    )
    daily_rows = process_tsv(
        os.path.join(RAW_BPCC, "daily_kas_Arab.tsv"),
        "ai4bharat/BPCC:daily", "CC-BY-4.0 / CC0-1.0 (AI4Bharat BPCC)", "human",
        exc, seen_e, seen_s, rejects, min_words=2, min_mpw=0.0,
    )
    wiki_rows = process_tsv(
        os.path.join(RAW_BPCC, "wiki_kas_Arab.tsv"),
        "ai4bharat/BPCC:wiki", "CC-BY-4.0 / CC0-1.0 (AI4Bharat BPCC)", "human",
        exc, seen_e, seen_s, rejects, min_words=3, min_mpw=0.0,
    )
    nseed_rows = process_tsv(
        os.path.join(RAW_BPCC, "nllb_seed_kas_Arab.tsv"),
        "ai4bharat/BPCC:nllb_seed", "CC0-1.0 (AI4Bharat BPCC)", "human",
        exc, seen_e, seen_s, rejects, min_words=3, min_mpw=0.0,
    )
    wiki_rows.extend(nseed_rows)

    mined_rows = process_tsv(
        os.path.join(RAW_BPCC, "nllb_filtered_kas_Arab.tsv"),
        "ai4bharat/BPCC:nllb_filtered", "CC0-1.0 (AI4Bharat BPCC mined)", "silver_mined",
        exc, seen_e, seen_s, rejects, min_words=3, min_mpw=0.25,
    )

    outputs = {
        "bpcc_seed_human_en_ks.jsonl": seed_rows,
        "bpcc_daily_conv_en_ks.jsonl": daily_rows,
        "bpcc_wiki_en_ks.jsonl": wiki_rows,
        "bpcc_nllb_filtered_silver.jsonl": mined_rows,
    }

    stats = {}
    for fname, rows in outputs.items():
        path = os.path.join(OUT_DIR, fname)
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        st = summarize_file(path, lambda r: r["kashmiri"])
        stats[fname] = st
        sz = os.path.getsize(path) / (1024 * 1024)
        errs = (st["devanagari_hits"] + st["sharada_hits"] + st["other_indic_hits"] +
                st["r12a_forbidden_hits"] + st["non_ks_arabic_hits"] + st["detached_maddah_hits"] +
                st["bad_noon_ghunna_hits"] + st["non_nfc_rows"])
        print(f"WROTE {fname:32s} {sz:5.2f} MB | rows={st['rows']:>7,} | words={st['total_kashmiri_words']:>9,} | mpw={st['avg_marks_per_word']:.4f} | errs={errs}")

    # Manifest
    manifest = {
        "round": "expansion_round7_bpcc",
        "source": "ai4bharat/BPCC (kas_Arab)",
        "note": "Human-verified seed/daily/wiki splits are kept separate from LaBSE-mined nllb_filtered (silver_mined). Zero overlap with uqab_v1, nawabhussain, injilashah, Rounds 3/5, koshur-eval-v1, cipher evals, or FLORES-200.",
        "files": stats,
        "eval_overlap_blocks": {k: v for k, v in rejects.items() if "eval" in k},
        "top_rejections": dict(rejects.most_common(35)),
    }
    with open(os.path.join(OUT_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # Honest random spot-check (5 per file)
    rng = random.Random(42)
    for fname, rows in outputs.items():
        if not rows:
            continue
        print(f"\n=== SPOT CHECK {fname} (5/{len(rows):,}) ===")
        for i, r in enumerate(rng.sample(rows, min(5, len(rows))), 1):
            print(f"  {i}. [{r['tier']} | mpw={r['marks_per_word']}] EN: {r['english'][:75]} => KS: {r['kashmiri'][:90]}")


if __name__ == "__main__":
    main()
