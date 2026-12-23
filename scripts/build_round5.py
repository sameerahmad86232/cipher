"""Build Uqab 1.2 Round 5 expansion outputs under data/uqab_11/expansion_round5/:
1. meta_wikimedia_ks_arab.jsonl         - Strictly r12a-filtered CC BY-SA 4.0 modern Kashmiri prose (93 pages)
2. vikaspedia_ks_arab_cached.jsonl      - Strictly r12a-filtered Kashmiri paragraphs from FineWeb-2 cached ks.vikaspedia.in (ODC-BY 1.0)
3. aksharantar_ks_arab_roman.jsonl      - Strictly r12a-filtered ks-Arab <-> Roman transliteration pairs (ai4bharat/Aksharantar kas.zip)
4. enwiki_kashmir_round5_cards.jsonl    - Sanitized CC BY-SA 4.0 Kashmir history/geo/poetry/food cards + Wikivoyage travel guides (lang="en", RAG only)
5. manifest.json                        - Exact row counts, strict zero-violation audits, rejections, sources, and licenses
"""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
import zipfile
from collections import Counter

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from ks_validator import (
    DEVANAGARI_RE,
    ExclusionIndex,
    NON_KS_ARABIC_RE,
    OTHER_INDIC_RE,
    R12A_FORBIDDEN_RE,
    SHARADA_RE,
    dedup_key,
    exact_key,
    is_clean_ks_arab,
    normalize_ks_text,
    summarize_file,
)

RAW_DIR = "/home/antigravity/scratch/raw"
EXC_DIR = "/home/antigravity/scratch/exclusions"
OUT_DIR = os.path.join(REPO, "data", "uqab_11", "expansion_round5")


def sanitize_en_ref(text: str) -> str:
    txt = unicodedata.normalize("NFC", (text or "").strip())
    txt = DEVANAGARI_RE.sub("", txt)
    txt = SHARADA_RE.sub("", txt)
    txt = OTHER_INDIC_RE.sub("", txt)
    txt = R12A_FORBIDDEN_RE.sub("", txt)
    txt = NON_KS_ARABIC_RE.sub("", txt)
    txt = txt.replace("\u06BA", "ن").replace("\u0653", "")
    txt = re.sub(r"\(\s*[,;:/\-\s]*\)", "", txt)
    return re.sub(r"\s+", " ", txt).strip()


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    exc = ExclusionIndex()
    exc.load_exclusions(EXC_DIR)
    rejects: Counter = Counter()

    # 1. meta.wikimedia.org */ks-arab (CC BY-SA 4.0)
    meta_in = os.path.join(RAW_DIR, "meta_wikimedia_ks_arab.jsonl")
    meta_out = os.path.join(OUT_DIR, "meta_wikimedia_ks_arab.jsonl")
    seen_m_e, seen_m_s = set(), set()
    meta_rows = []
    if os.path.exists(meta_in):
        with open(meta_in, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                txt = normalize_ks_text(r["text"])
                ok, reason, audit = is_clean_ks_arab(txt, min_words=5, min_marks_per_word=0.25, reject_urdu_hits=2, max_latin_ratio=0.15)
                if not ok:
                    rejects[f"meta_wikimedia:{reason}"] += 1
                    continue
                ov = exc.check_overlap(txt)
                if ov:
                    rejects[f"meta_wikimedia:overlap_{ov}"] += 1
                    continue
                ek, sk = exact_key(txt), dedup_key(txt)
                if ek in seen_m_e or sk in seen_m_s:
                    rejects["meta_wikimedia:dup"] += 1
                    continue
                seen_m_e.add(ek)
                seen_m_s.add(sk)
                meta_rows.append({
                    "title": r["title"],
                    "text": txt,
                    "word_count": audit["word_count"],
                    "marks_per_word": audit["marks_per_word"],
                    "tier": "gold" if audit["marks_per_word"] >= 0.8 else "silver",
                    "revid": r["revid"],
                    "source_url": r["source_url"],
                    "source": "meta.wikimedia.org:ks-arab",
                    "license": "CC BY-SA 4.0",
                })
    with open(meta_out, "w", encoding="utf-8") as f:
        for r in meta_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 2. FineWeb-2 cached ks.vikaspedia.in (modern GoI Kashmiri health/agri/gov/finance portal)
    fw_in = os.path.join(RAW_DIR, "fineweb2_vikaspedia_ks.jsonl")
    vk_out = os.path.join(OUT_DIR, "vikaspedia_ks_arab_cached.jsonl")
    seen_v_e, seen_v_s = set(), set()
    vk_rows = []
    if os.path.exists(fw_in):
        with open(fw_in, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if "ks.vikaspedia.in" not in r.get("url", ""):
                    continue
                for para in re.split(r"\n+", r.get("text", "")):
                    para = para.strip()
                    if len(para) < 40:
                        continue
                    txt = normalize_ks_text(para)
                    ok, reason, audit = is_clean_ks_arab(txt, min_words=5, min_marks_per_word=0.25, reject_urdu_hits=2, max_latin_ratio=0.15)
                    if not ok:
                        rejects[f"vikaspedia:{reason}"] += 1
                        continue
                    ov = exc.check_overlap(txt)
                    if ov:
                        rejects[f"vikaspedia:overlap_{ov}"] += 1
                        continue
                    ek, sk = exact_key(txt), dedup_key(txt)
                    if ek in seen_v_e or sk in seen_v_s:
                        rejects["vikaspedia:dup"] += 1
                        continue
                    seen_v_e.add(ek)
                    seen_v_s.add(sk)
                    vk_rows.append({
                        "url": r["url"],
                        "text": txt,
                        "word_count": audit["word_count"],
                        "marks_per_word": audit["marks_per_word"],
                        "tier": "gold" if audit["marks_per_word"] >= 0.8 else "silver",
                        "source_url": r["url"],
                        "source": "fineweb2:ks.vikaspedia.in",
                        "license": "ODC-BY-1.0 (FineWeb-2) / Vikaspedia",
                    })
    with open(vk_out, "w", encoding="utf-8") as f:
        for r in vk_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 3. ai4bharat/Aksharantar kas.zip (ks-Arab <-> Roman transliteration pairs)
    ak_zip = os.path.join(RAW_DIR, "aksharantar", "kas.zip")
    ak_out = os.path.join(OUT_DIR, "aksharantar_ks_arab_roman.jsonl")
    seen_ak = set()
    ak_rows = []
    if os.path.exists(ak_zip):
        with zipfile.ZipFile(ak_zip) as zf:
            for nm in sorted(zf.namelist()):
                if not nm.endswith(".json"):
                    continue
                split = nm.replace("kas_", "").replace(".json", "")
                for line in zf.read(nm).decode("utf-8", errors="replace").splitlines():
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    ks = normalize_ks_text(r.get("native word", ""))
                    rom = (r.get("english word") or "").strip()
                    if not ks or not rom or not re.fullmatch(r"[A-Za-z'\- ]{1,60}", rom):
                        rejects["aksharantar:bad_roman"] += 1
                        continue
                    ok, reason, audit = is_clean_ks_arab(ks, min_words=1, min_marks_per_word=0.0, reject_urdu_hits=None, max_latin_ratio=0.0)
                    if not ok:
                        rejects[f"aksharantar:{reason}"] += 1
                        continue
                    # Block eval exact/skel hits (skip ngram8 since single words)
                    if exact_key(ks) in exc.eval_exact or dedup_key(ks) in exc.eval_skel:
                        rejects["aksharantar:overlap_eval"] += 1
                        continue
                    k = (ks, rom.lower())
                    if k in seen_ak:
                        rejects["aksharantar:dup"] += 1
                        continue
                    seen_ak.add(k)
                    ak_rows.append({
                        "kashmiri": ks,
                        "roman": rom,
                        "split": split,
                        "marks_per_word": audit["marks_per_word"],
                        "source_url": "https://huggingface.co/datasets/ai4bharat/Aksharantar/blob/main/kas.zip",
                        "source": f"ai4bharat/Aksharantar:{split}",
                        "license": "CC-BY-4.0 / CC0 (AI4Bharat Aksharantar)",
                    })
    with open(ak_out, "w", encoding="utf-8") as f:
        for r in ak_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 4. Extended en.wikipedia.org (244 articles) + en.wikivoyage.org (52 cards), sanitized (lang="en", RAG only)
    en_out = os.path.join(OUT_DIR, "enwiki_kashmir_round5_cards.jsonl")
    en_rows = []
    seen_en = set()
    for fn in ["enwiki_kashmir_round5.jsonl", "enwikivoyage_kashmir.jsonl"]:
        p = os.path.join(RAW_DIR, fn)
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                txt = sanitize_en_ref(r.get("text", ""))
                if len(txt) < 80:
                    continue
                k = exact_key(txt)
                if k in seen_en:
                    continue
                seen_en.add(k)
                en_rows.append({
                    "title": r["title"],
                    "section": r.get("section", "Overview"),
                    "lang": "en",
                    "text": txt,
                    "revid": r.get("revid", 0),
                    "source_url": r.get("source_url", ""),
                    "source": r.get("source", ""),
                    "license": r.get("license", "CC BY-SA 4.0"),
                    "tier": "gold",
                    "trainingEligible": False,
                })
    with open(en_out, "w", encoding="utf-8") as f:
        for r in en_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    manifest = {
        "round": "expansion_round5",
        "files": {
            "meta_wikimedia_ks_arab.jsonl": summarize_file(meta_out, lambda r: r["text"]),
            "vikaspedia_ks_arab_cached.jsonl": summarize_file(vk_out, lambda r: r["text"]),
            "aksharantar_ks_arab_roman.jsonl": summarize_file(ak_out, lambda r: r["kashmiri"]),
            "enwiki_kashmir_round5_cards.jsonl": {
                "rows": len(en_rows),
                "unique_articles": len({r["title"] for r in en_rows}),
                "lang": "en (RAG reference only; zero Indic/bad Arabic chars)",
                "license": "CC BY-SA 4.0",
            },
        },
        "rejected_counts": dict(rejects.most_common(25)),
        "checked_and_skipped": {
            "query.wikidata.org/sparql": "Read timed out on both ks SPARQL queries; wbgetentities API works for specific QIDs.",
            "CohereForAI/aya_dataset": "Apache 2.0, checked README — no Kashmiri (kas) subset present.",
            "ZaanKoshur/Zaan-Koshur": "CC BY 4.0, clips.csv is header-only (0 rows) and transcriptions/ is empty.",
            "QasimMughal05/Kashmiri-AI-Toolkit": "MIT, contains only a 1.2 KB sample sentiment CSV.",
        },
    }
    with open(os.path.join(OUT_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    for k in ("meta_wikimedia_ks_arab.jsonl", "vikaspedia_ks_arab_cached.jsonl", "aksharantar_ks_arab_roman.jsonl"):
        st = manifest["files"][k]
        errs = (st["devanagari_hits"] + st["sharada_hits"] + st["other_indic_hits"] +
                st["r12a_forbidden_hits"] + st["non_ks_arabic_hits"] + st["detached_maddah_hits"] +
                st["bad_noon_ghunna_hits"] + st["non_nfc_rows"])
        print(f"ROUND5 {k:34s}: rows={st['rows']:>6}  words={st['total_kashmiri_words']:>7}  mpw={st['avg_marks_per_word']:.4f}  errs={errs}")
    print(f"ROUND5 enwiki+wikivoyage cards    : rows={len(en_rows):>6}  unique_articles={len({r['title'] for r in en_rows})}")


if __name__ == "__main__":
    main()
