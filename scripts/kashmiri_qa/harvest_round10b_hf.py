#!/usr/bin/env python3
"""Harvest Round 10b open-license Hugging Face Kashmiri (ks-Arab) corpora:
- cfilt/IITB-IndicMonoDoc (ks/, cc-by-4.0, pure text shards)
- yimberzol/project-zoon-preview (metadata.csv only, no audio)
- HPLT/HPLT2.0_cleaned (kas_Arab, cc0-1.0 — covers CC0-archived news/blogs)
- facebook/omnilingual-asr-corpus (kas_Arab train, cc-by-4.0 — text column only)
- Omarrran/kashmiri_tts_hf_dataset (mit — long interview transcripts)
- Omarrran/kashmiri_single_speaker_ttd_hf_dataset_2024 (text column only)
- muneebharoon/whisper-kashmiri (text column only)

Strictly applies r12a canonicalization, rejects Devanagari/Sharada/Urdu drift/
bad ں/conflicting vowels/repetition loops, decontaminates vs FLORES+ & Koshur-Eval
v1.1, and deduplicates vs v3 + Round 10 Krish + koshur-synthocr polished.
"""
from __future__ import annotations

from collections import Counter
import csv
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

TMP_DIR = pathlib.Path("/tmp/round10b_hf")
OUT_DIR = pathlib.Path("data/uqab_11/expansion_round10_open")
OUT_FILE = OUT_DIR / "round10b_hf_clean.jsonl"
MANIFEST_FILE = OUT_DIR / "round10b_hf_manifest.json"

DEV_SHRD = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653\u06c5\u0614]")
CONFLICT_V = re.compile(r"[\u064e\u064f\u0650\u0654\u0655\u0656\u0657\u065a\u065f]{2,}")
URDU_STRONG = re.compile(r"(?:^|\s)(کیوں|نہیں|تھا|تھی|ہیں|کرتا|کرتی|گئی|کیسے|آپ|ہمیں|انہوں|کیا ہے)(?:\s|[۔؟!،]|$)")
PHONE8 = re.compile(r"\d{8,}")
ARAB_WORD = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")


def get_json(url: str, timeout: int = 30):
    req = urllib.request.Request(url, headers={"User-Agent": "UqabResearch/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def download_file(url: str, dst: pathlib.Path, timeout: int = 180) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "UqabResearch/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r, dst.open("wb") as f:
        while True:
            buf = r.read(1024 * 1024)
            if not buf:
                break
            f.write(buf)
    return dst.stat().st_size


def has_bad_ghunna(text: str) -> bool:
    if "\u06ba" not in text:
        return False
    for raw_w in text.split():
        w = raw_w.strip("،۔؟!.,:«»\"'()[]؛")
        if "\u06ba" in w and w not in VALID_FINAL_GHUNNA_TOKENS:
            return True
    return False


def has_ngram_loop(text: str) -> bool:
    ws = ARAB_WORD.findall(text)
    if len(ws) < 9:
        return False
    c3 = Counter(" ".join(ws[i : i + 3]) for i in range(len(ws) - 2))
    return any(v >= 3 for v in c3.values())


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

    for p in (
        OUT_DIR / "krish_new_ks_arab_sentences.jsonl",
        OUT_DIR / "koshur_synthocr_polished.jsonl",
    ):
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    seen.add(exact_fingerprint(json.loads(line)["text"]))
    return eval_ex, eval_k8, seen


def main() -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    eval_ex, eval_k8, seen = load_guardrails()
    print(f"Guardrails loaded: eval_ex={len(eval_ex):,}, eval_k8={len(eval_k8):,}, seen={len(seen):,}", flush=True)

    kept_by_src = Counter()
    words_by_src = Counter()
    drops_by_src: dict[str, Counter] = {}
    mpw_sum = 0.0
    kept_total = 0
    words_total = 0

    out_f = OUT_FILE.open("w", encoding="utf-8")

    def accept(raw_text: str, src: str, lic: str, min_words: int = 3, min_mpw: float = 0.25, extra: dict | None = None) -> None:
        nonlocal mpw_sum, kept_total, words_total
        dr = drops_by_src.setdefault(src, Counter())
        if not raw_text:
            return
        for raw_ln in str(raw_text).splitlines():
            ln = re.sub(r"\s+", " ", raw_ln).strip()
            if not ln:
                continue
            t = strict_norm(ln)
            if DEV_SHRD.search(t) or OTHER_INDIC.search(t):
                dr["indic"] += 1
                continue
            if BAD_ARAB.search(t):
                dr["bad_arab"] += 1
                continue
            if has_bad_ghunna(t):
                dr["bad_ghunna"] += 1
                continue
            if CONFLICT_V.search(t):
                dr["conflicting_vowel"] += 1
                continue
            if URDU_STRONG.search(t):
                dr["urdu_strong"] += 1
                continue
            if PHONE8.search(t):
                dr["phone8"] += 1
                continue
            if has_ngram_loop(t):
                dr["loop"] += 1
                continue
            if t != unicodedata.normalize("NFC", t):
                dr["non_nfc"] += 1
                continue
            d = compute_diacritic_density(t)
            if d["arabic_words"] < min_words:
                dr["short"] += 1
                continue
            if d["marks_per_word"] < min_mpw:
                dr["low_diac"] += 1
                continue
            fp = exact_fingerprint(t)
            if fp in eval_ex or (ng8(t) & eval_k8):
                dr["eval_overlap"] += 1
                continue
            if fp in seen:
                dr["dup"] += 1
                continue
            seen.add(fp)
            rec = {
                "text": t,
                "word_count": d["arabic_words"],
                "marks_per_word": d["marks_per_word"],
                "source": src,
                "license": lic,
            }
            if extra:
                rec.update(extra)
            out_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            kept_by_src[src] += 1
            words_by_src[src] += d["arabic_words"]
            mpw_sum += d["marks_per_word"]
            kept_total += 1
            words_total += d["arabic_words"]

    # 1. cfilt/IITB-IndicMonoDoc (ks/, cc-by-4.0)
    print("\n[1/7] cfilt/IITB-IndicMonoDoc ks/ ...", flush=True)
    try:
        ks_tree = get_json("https://huggingface.co/api/datasets/cfilt/IITB-IndicMonoDoc/tree/main/ks")
        for x in ks_tree:
            path = x["path"]
            if not path.endswith(".txt"):
                continue
            dst = TMP_DIR / pathlib.Path(path).name
            sz = download_file(f"https://huggingface.co/datasets/cfilt/IITB-IndicMonoDoc/resolve/main/{path}", dst)
            print(f"  DL {path}: {sz/1024/1024:.2f} MB", flush=True)
            txt = dst.read_text(encoding="utf-8", errors="replace")
            accept(txt, "cfilt/IITB-IndicMonoDoc:ks", "cc-by-4.0", min_words=4, min_mpw=0.25)
            dst.unlink(missing_ok=True)
        print(f"  -> kept={kept_by_src['cfilt/IITB-IndicMonoDoc:ks']:,} ({words_by_src['cfilt/IITB-IndicMonoDoc:ks']:,} w)", flush=True)
    except Exception as e:
        print(f"  ERR IndicMonoDoc: {e}", flush=True)

    # 2. HPLT/HPLT2.0_cleaned (kas_Arab, cc0-1.0) — captures CC0-archived blogs/news cleanly
    print("\n[2/7] HPLT/HPLT2.0_cleaned kas_Arab ...", flush=True)
    try:
        dst = TMP_DIR / "hplt2_kas_arab.parquet"
        sz = download_file("https://huggingface.co/datasets/HPLT/HPLT2.0_cleaned/resolve/main/kas_Arab/train-00000-of-00001.parquet", dst)
        tbl = pq.read_table(dst, columns=["text", "u"])
        print(f"  DL hplt2: {sz/1024/1024:.2f} MB, {tbl.num_rows:,} docs", flush=True)
        urls = tbl["u"].to_pylist()
        texts = tbl["text"].to_pylist()
        for doc_u, doc_t in zip(urls, texts):
            # Split long documents into paragraphs/sentences so short clean paragraphs survive
            accept(doc_t or "", "HPLT/HPLT2.0_cleaned:kas_Arab", "cc0-1.0", min_words=4, min_mpw=0.25, extra={"url": doc_u or ""})
        dst.unlink(missing_ok=True)
        print(f"  -> kept={kept_by_src['HPLT/HPLT2.0_cleaned:kas_Arab']:,} ({words_by_src['HPLT/HPLT2.0_cleaned:kas_Arab']:,} w)", flush=True)
    except Exception as e:
        print(f"  ERR HPLT2: {e}", flush=True)

    # 3. yimberzol/project-zoon-preview (metadata.csv ONLY)
    print("\n[3/7] yimberzol/project-zoon-preview metadata.csv ...", flush=True)
    try:
        dst = TMP_DIR / "zoon_metadata.csv"
        sz = download_file("https://huggingface.co/datasets/yimberzol/project-zoon-preview/resolve/main/metadata.csv", dst)
        with dst.open(encoding="utf-8", errors="replace") as f:
            rd = list(csv.DictReader(f))
        print(f"  DL zoon metadata.csv: {sz/1024:.1f} KB, {len(rd):,} rows, cols={list(rd[0].keys()) if rd else []}", flush=True)
        for r in rd:
            txt = r.get("sentence") or r.get("text") or r.get("transcription") or r.get("transcript") or ""
            accept(txt, "yimberzol/project-zoon-preview", "custom_project_zoon_preview", min_words=3, min_mpw=0.25, extra={"from_wikipedia": r.get("from_wikipedia")})
        dst.unlink(missing_ok=True)
        print(f"  -> kept={kept_by_src['yimberzol/project-zoon-preview']:,} ({words_by_src['yimberzol/project-zoon-preview']:,} w)", flush=True)
    except Exception as e:
        print(f"  ERR zoon: {e}", flush=True)

    # Helper for HF parquet ASR datasets (check size, download, read text col only, delete immediately)
    def harvest_parquet_text(step: str, repo: str, tree_path: str, lic: str, max_file_mb: float = 450.0, text_cols: tuple[str, ...] = ("sentence", "text", "raw_text", "transcription", "transcript")):
        print(f"\n[{step}] {repo} ({tree_path}) ...", flush=True)
        try:
            arr = get_json(f"https://huggingface.co/api/datasets/{repo}/tree/main/{tree_path}")
            parqs = [x for x in arr if x["path"].endswith(".parquet") and "train" in pathlib.Path(x["path"]).name]
            for x in parqs:
                mb = (x.get("size") or 0) / 1024 / 1024
                if mb > max_file_mb:
                    print(f"  SKIP {x['path']} ({mb:.1f} MB > {max_file_mb} MB limit)", flush=True)
                    continue
                dst = TMP_DIR / pathlib.Path(x["path"]).name
                download_file(f"https://huggingface.co/datasets/{repo}/resolve/main/{x['path']}", dst, timeout=240)
                try:
                    pf = pq.ParquetFile(dst)
                    avail = pf.schema.names
                    col = next((c for c in text_cols if c in avail), None)
                    if not col:
                        print(f"  NO TEXT COL in {x['path']} (cols={avail})", flush=True)
                        continue
                    vals = pq.read_table(dst, columns=[col])[col].to_pylist()
                    print(f"  READ {x['path']} ({mb:.1f} MB, {len(vals):,} rows, col={col})", flush=True)
                    for v in vals:
                        if v:
                            accept(str(v), repo, lic, min_words=3, min_mpw=0.25)
                finally:
                    dst.unlink(missing_ok=True)
            print(f"  -> kept={kept_by_src[repo]:,} ({words_by_src[repo]:,} w)", flush=True)
        except Exception as e:
            print(f"  ERR {repo}: {e}", flush=True)

    # 4. Omarrran/kashmiri_tts_hf_dataset (MIT)
    harvest_parquet_text("4/7", "Omarrran/kashmiri_tts_hf_dataset", "data", "mit", max_file_mb=400.0)
    # 5. facebook/omnilingual-asr-corpus (cc-by-4.0)
    harvest_parquet_text("5/7", "facebook/omnilingual-asr-corpus", "data/kas_Arab", "cc-by-4.0", max_file_mb=500.0)
    # 6. Omarrran/kashmiri_single_speaker_ttd_hf_dataset_2024
    harvest_parquet_text("6/7", "Omarrran/kashmiri_single_speaker_ttd_hf_dataset_2024", "data", "check_no_spdx_card", max_file_mb=500.0)
    # 7. muneebharoon/whisper-kashmiri
    harvest_parquet_text("7/7", "muneebharoon/whisper-kashmiri", "data", "check_no_spdx_card", max_file_mb=400.0)

    out_f.close()

    manifest = {
        "round": "10b_hf_open",
        "kept_total_rows": kept_total,
        "kept_total_words": words_total,
        "avg_marks_per_word": round(mpw_sum / kept_total, 4) if kept_total else 0.0,
        "kept_by_source": {k: {"rows": kept_by_src[k], "words": words_by_src[k]} for k in sorted(kept_by_src)},
        "drops_by_source": {k: dict(v) for k, v in sorted(drops_by_src.items())},
        "output_file": str(OUT_FILE),
        "script_guarantees": "strict_r12a, 0 Devanagari/Sharada/other Indic/bad_arab/bad_ghunna/conflicting_vowel/urdu_strong/phone8/loop/non_nfc/eval_overlap",
    }
    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n=== DONE ROUND 10B ===")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
