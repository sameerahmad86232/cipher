#!/usr/bin/env python3
"""Stream-extract clean, leak-free, strictly ks-Arab (r12a v32) prose from
Faizaniqbal/koshur-synthocr (31 parquet shards, deleting each shard right after
reading so disk usage stays tiny). Deduplicates against hf_perso_arabic_v3,
Krish187653 Round 10 sentences, FLORES+ dev/devtest, and Koshur-Eval v1.1.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import pathlib
import re
import sys
import unicodedata
import urllib.request

import pyarrow.parquet as pq

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, exact_fingerprint
from scripts.kashmiri_qa.scorer import VALID_FINAL_GHUNNA_TOKENS, compute_diacritic_density

REPO = "Faizaniqbal/koshur-synthocr"
TMP_DIR = pathlib.Path("/tmp/round10_synthocr")
OUT_DIR = pathlib.Path("data/uqab_11/expansion_round10_open")
OUT_FILE = OUT_DIR / "koshur_synthocr_clean_new.jsonl"
MANIFEST_FILE = OUT_DIR / "koshur_synthocr_manifest.json"

DEV_SHRD = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653\u06c5\u0614]")
CONFLICT_V = re.compile(r"[\u064e\u064f\u0650\u0654\u0655\u0656\u0657\u065a\u065f]{2,}")
PHONE8 = re.compile(r"\d{8,}")
ARAB_WORD = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")


def has_bad_ghunna(text: str) -> bool:
    if "\u06ba" not in text:
        return False
    for raw_w in text.split():
        w = raw_w.strip("،۔؟!.,:«»\"'()[]؛")
        if "\u06ba" in w and w not in VALID_FINAL_GHUNNA_TOKENS:
            return True
    return False


def ng8(text: str) -> set[str]:
    ws = ARAB_WORD.findall(text)
    return {" ".join(ws[i : i + 8]) for i in range(len(ws) - 7)} if len(ws) >= 8 else set()


def strict_norm(text: str) -> str:
    return canonicalize_kashmiri(text.replace("\u06c5", "\u06c4").replace("\u0614", ""), strict_r12a=True)["normalized"]


def load_guardrails() -> tuple[set[str], set[str], set[str]]:
    eval_ex: set[str] = set()
    eval_k8: set[str] = set()
    for fn in ("/tmp/flores_plus/dev_kas_Arab.jsonl", "/tmp/flores_plus/devtest_kas_Arab.jsonl"):
        p = pathlib.Path(fn)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    t = json.loads(line).get("text", "")
                    eval_ex.add(exact_fingerprint(t))
                    eval_k8.update(ng8(t))
    for rel in (
        "training-data/ud-kashmiri-zaan/evaluation.jsonl",
        "training-data/opus-en-ks/evaluation-silver.jsonl",
        "data/uqab_11/heldout_probes.jsonl",
        "data/uqab_11/kashmiri_native_bench.jsonl",
        "data/uqab_11/koshur_eval/proverb_mcq_knowles_1885.jsonl",
    ):
        p = pathlib.Path(rel)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    o = json.loads(line)
                    for k in ("kashmiri", "prompt", "reference"):
                        v = o.get(k)
                        if isinstance(v, str) and ARAB_WORD.search(v):
                            eval_ex.add(exact_fingerprint(v))
                            eval_k8.update(ng8(v))

    seen: set[str] = set()
    v3_data = pathlib.Path("data/uqab_11/hf_perso_arabic_v3/data")
    for sp in ("cpt", "parallel_en_ks", "silver_mt_en_ks", "news_ks_arab", "sft_gold", "sft_silver", "fact_cards"):
        p = v3_data / f"{sp}.jsonl"
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            o = json.loads(line)
            t = o.get("kashmiri") or o.get("text") or o.get("fact_ks") or ""
            if not t and isinstance(o.get("messages"), list):
                t = " ".join(m["content"] for m in o["messages"] if m["role"] == "assistant")
            if t:
                seen.add(exact_fingerprint(t))

    # Also dedup against Round 10 Krish sentences
    kr_p = OUT_DIR / "krish_new_ks_arab_sentences.jsonl"
    if kr_p.exists():
        for line in kr_p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                seen.add(exact_fingerprint(json.loads(line)["text"]))
    return eval_ex, eval_k8, seen


def fetch_shard(path_rel: str) -> tuple[str, pathlib.Path]:
    dst = TMP_DIR / pathlib.Path(path_rel).name
    # Reuse shard 0 already downloaded in /tmp/round10_raw if present
    cached0 = pathlib.Path("/tmp/round10_raw/koshur_synthocr_0.parquet")
    if path_rel == "data/mixed-00000.parquet" and cached0.exists():
        return path_rel, cached0
    url = f"https://huggingface.co/datasets/{REPO}/resolve/main/{path_rel}"
    req = urllib.request.Request(url, headers={"User-Agent": "UqabResearch/1.0"})
    with urllib.request.urlopen(req, timeout=240) as resp, dst.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    return path_rel, dst


def main() -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    tree_url = f"https://huggingface.co/api/datasets/{REPO}/tree/main/data"
    shards = [x["path"] for x in json.loads(urllib.request.urlopen(tree_url, timeout=30).read().decode("utf-8"))]
    print(f"Found {len(shards)} shards in {REPO}", flush=True)

    eval_ex, eval_k8, seen = load_guardrails()
    print(f"Loaded guardrails: eval_ex={len(eval_ex):,}, eval_k8={len(eval_k8):,}, seen={len(seen):,}", flush=True)

    stats = Counter()
    per_split = Counter()
    kept_rows = 0
    kept_words = 0
    mpw_sum = 0.0

    # Process in small batches of 3 to bound peak disk (< 1 GB) and keep downloads overlapped
    with OUT_FILE.open("w", encoding="utf-8") as out_f:
        with ThreadPoolExecutor(max_workers=2) as ex:
            batch_size = 3
            for start in range(0, len(shards), batch_size):
                batch = shards[start : start + batch_size]
                for path_rel, local_p in ex.map(fetch_shard, batch):
                    split_tag = pathlib.Path(path_rel).name.split("-")[0]
                    try:
                        tbl = pq.read_table(local_p, columns=["text", "sample_type"])
                    except Exception as e:
                        print(f"ERR reading {path_rel}: {e}", flush=True)
                        stats["shard_read_err"] += 1
                        continue
                    finally:
                        if local_p.parent == TMP_DIR and local_p.exists():
                            local_p.unlink()

                    texts = tbl["text"].to_pylist()
                    shard_new = 0
                    for raw_t in texts:
                        stats["raw_rows"] += 1
                        if not raw_t:
                            stats["empty"] += 1
                            continue
                        # Split multi-line pages into clean paragraphs/lines when newline-separated
                        lines = [ln.strip() for ln in str(raw_t).splitlines() if ln.strip()]
                        for ln in lines:
                            t = strict_norm(re.sub(r"\s+", " ", ln))
                            if DEV_SHRD.search(t) or OTHER_INDIC.search(t):
                                stats["indic_leak"] += 1
                                continue
                            if BAD_ARAB.search(t):
                                stats["bad_arab"] += 1
                                continue
                            if has_bad_ghunna(t):
                                stats["bad_ghunna"] += 1
                                continue
                            if CONFLICT_V.search(t):
                                stats["conflicting_vowel"] += 1
                                continue
                            if PHONE8.search(t):
                                stats["phone8"] += 1
                                continue
                            if t != unicodedata.normalize("NFC", t):
                                stats["non_nfc"] += 1
                                continue
                            d = compute_diacritic_density(t)
                            if d["arabic_words"] < 4:
                                stats["too_short"] += 1
                                continue
                            if d["marks_per_word"] < 0.30:
                                stats["low_diac"] += 1
                                continue
                            fp = exact_fingerprint(t)
                            if fp in eval_ex or (ng8(t) & eval_k8):
                                stats["eval_overlap"] += 1
                                continue
                            if fp in seen:
                                stats["dup"] += 1
                                continue
                            seen.add(fp)
                            rec = {
                                "text": t,
                                "word_count": d["arabic_words"],
                                "marks_per_word": d["marks_per_word"],
                                "split_orig": split_tag,
                                "source": f"{REPO} (derived from Omarrran/koshur-synthocr)",
                                "license_note": "no_spdx_card_review_before_public_hf",
                            }
                            out_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                            kept_rows += 1
                            kept_words += d["arabic_words"]
                            mpw_sum += d["marks_per_word"]
                            per_split[split_tag] += 1
                            shard_new += 1
                    print(
                        f"  [{path_rel}] rows={len(texts):,} new={shard_new:,} | total_kept={kept_rows:,} ({kept_words:,} words)",
                        flush=True,
                    )

    # Clean up cached shard 0 too
    cached0 = pathlib.Path("/tmp/round10_raw/koshur_synthocr_0.parquet")
    if cached0.exists():
        cached0.unlink()

    manifest = {
        "source": REPO,
        "upstream": "Omarrran/koshur-synthocr",
        "shards_total": len(shards),
        "kept_rows": kept_rows,
        "kept_kashmiri_words": kept_words,
        "avg_marks_per_word": round(mpw_sum / kept_rows, 4) if kept_rows else 0.0,
        "kept_by_split": dict(per_split),
        "stats": dict(stats),
        "output_file": str(OUT_FILE),
        "script_guarantees": "strict_r12a, 0 Devanagari/Sharada/other Indic/bad_arab/bad_ghunna/conflicting_vowel/non_nfc/phone8/eval_overlap",
    }
    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n=== DONE ===")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
