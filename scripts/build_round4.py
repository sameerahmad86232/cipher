"""Build Uqab 1.2 Round 4 outputs:
1. enwiki_kashmir_reference_cards.jsonl - 486 CC BY-SA 4.0 English reference cards for missing Kashmir cultural/heritage/folk/geo topics
2. en_wiktionary_forms_ks_arab.jsonl   - Strictly r12a-filtered non-lemma/multiword/idiom Kashmiri entries (deduped vs uqab_v1 + Round 3 + evals)
3. historical_knowles_1885_reference.json - Quarantine metadata for Knowles 1885 (Public Domain, trainingEligible=false)
4. manifest.json                       - Exact audits, licenses, and unreachable/blocked portal notes
"""

from __future__ import annotations

import json
import os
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

RAW_DIR = "/home/antigravity/scratch/raw"
EXC_DIR = "/home/antigravity/scratch/exclusions"
OUT_DIR = os.path.join(REPO, "data", "uqab_11", "expansion_round4")


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    exc = ExclusionIndex()
    exc.load_exclusions(EXC_DIR)

    # Also exclude Round 3 lexicon entries
    r3_lex = os.path.join(REPO, "data", "uqab_11", "expansion_round3", "lexicon_new_ks_arab.jsonl")
    if os.path.exists(r3_lex):
        with open(r3_lex, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                exc.add_train_text(r.get("kashmiri", ""), "round3/lexicon")

    # 1. English Kashmir reference cards (CC BY-SA 4.0, strictly tagged lang="en", zero Indic/bad Arabic chars)
    import re as _re
    from ks_validator import DEVANAGARI_RE, SHARADA_RE, OTHER_INDIC_RE, R12A_FORBIDDEN_RE, NON_KS_ARABIC_RE
    en_in = os.path.join(RAW_DIR, "enwiki_kashmir_cards.jsonl")
    en_out = os.path.join(OUT_DIR, "enwiki_kashmir_reference_cards.jsonl")
    en_rows = []
    seen_en = set()
    if os.path.exists(en_in):
        with open(en_in, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                txt = unicodedata.normalize("NFC", (r.get("text") or "").strip())
                txt = DEVANAGARI_RE.sub("", txt)
                txt = SHARADA_RE.sub("", txt)
                txt = OTHER_INDIC_RE.sub("", txt)
                txt = R12A_FORBIDDEN_RE.sub("", txt)
                txt = NON_KS_ARABIC_RE.sub("", txt)
                txt = txt.replace("\u06BA", "ن").replace("\u0653", "")
                txt = _re.sub(r"\(\s*[,;:/\-\s]*\)", "", txt)
                txt = _re.sub(r"\s+", " ", txt).strip()
                if len(txt) < 80:
                    continue
                k = exact_key(txt)
                if k in seen_en:
                    continue
                seen_en.add(k)
                en_rows.append({
                    "title": r["title"],
                    "section": r["section"],
                    "lang": "en",
                    "text": txt,
                    "revid": r["revid"],
                    "source_url": r["source_url"],
                    "source": r["source"],
                    "license": "CC BY-SA 4.0",
                    "tier": "gold",
                    "trainingEligible": False,  # Reference/RAG only — NOT ks-Arab training data
                })
    with open(en_out, "w", encoding="utf-8") as f:
        for r in en_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 2. Strictly r12a-filtered en.wiktionary non-lemma/multiword/idiom entries
    wikt_in = os.path.join(RAW_DIR, "en_wiktionary_forms_round4.jsonl")
    wikt_out = os.path.join(OUT_DIR, "en_wiktionary_forms_ks_arab.jsonl")
    wikt_rows = []
    wikt_rejects: Counter = Counter()
    seen_w_e = set()
    seen_w_s = set()
    if os.path.exists(wikt_in):
        with open(wikt_in, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                ks = normalize_ks_text(r.get("kashmiri", ""))
                ok, reason, audit = is_clean_ks_arab(ks, min_words=1, min_marks_per_word=0.0, reject_urdu_hits=1, max_latin_ratio=0.05)
                if not ok:
                    wikt_rejects[reason] += 1
                    continue
                ov = exc.check_overlap(ks)
                if ov:
                    wikt_rejects[f"overlap_{ov}"] += 1
                    continue
                ek, sk = exact_key(ks), dedup_key(ks)
                if ek in seen_w_e or sk in seen_w_s:
                    wikt_rejects["dup_internal"] += 1
                    continue
                seen_w_e.add(ek)
                seen_w_s.add(sk)
                wikt_rows.append({
                    "kashmiri": ks,
                    "definition_en": unicodedata.normalize("NFC", r["definition_en"].strip()),
                    "categories": r.get("categories", []),
                    "word_count": audit["word_count"],
                    "marks_per_word": audit["marks_per_word"],
                    "tier": "gold" if audit["marks_per_word"] >= 0.8 else "silver",
                    "source_url": r["source_url"],
                    "source": r["source"],
                    "license": r["license"],
                })
    with open(wikt_out, "w", encoding="utf-8") as f:
        for r in wikt_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    wikt_audit = summarize_file(wikt_out, lambda r: r["kashmiri"])

    # 3. Quarantine manifest for Knowles 1885 (Public Domain historical folklore, NOT raw OCR training data)
    knowles_meta = {
        "id": "knowles-1885-proverbs",
        "title": "A Dictionary of Kashmiri Proverbs & Sayings: Explained and Illustrated from the Rich and Interesting Folklore of the Valley",
        "creator": "Rev. J. Hinton Knowles",
        "year": 1885,
        "license": "Public domain (pre-1930 publication)",
        "source_url": "https://archive.org/details/dictionaryofkash00knowrich",
        "pdf_url": "https://archive.org/download/dictionaryofkash00knowrich/dictionaryofkash00knowrich.pdf",
        "trainingEligible": False,
        "policy": "Raw DjVu OCR contains 19th-century scan errors (e.g., 'J)m/', 'ovorscrupnlons', 'roan'). Kept strictly as a metadata pointer for future VLM OCR or human-verified proverb extraction — NOT mixed into rag_docs_v2.json or sft_gold.",
        "notes": "Same quality policy as training-data/wade-grammar/.",
    }
    with open(os.path.join(OUT_DIR, "historical_knowles_1885_reference.json"), "w", encoding="utf-8") as f:
        json.dump(knowles_meta, f, ensure_ascii=False, indent=2)

    manifest = {
        "round": "expansion_round4",
        "files": {
            "enwiki_kashmir_reference_cards.jsonl": {
                "rows": len(en_rows),
                "unique_articles": len({r["title"] for r in en_rows}),
                "lang": "en (RAG reference only; trainingEligible=false for ks-Arab models)",
                "license": "CC BY-SA 4.0",
            },
            "en_wiktionary_forms_ks_arab.jsonl": wikt_audit,
            "historical_knowles_1885_reference.json": {"trainingEligible": False, "status": "quarantined_metadata_only"},
        },
        "wiktionary_rejections": dict(wikt_rejects),
        "browser_portal_checks": {
            "https://jkbose.jk.gov.in/pages/ebooks.html": "Unreachable / timed out (ERR_TUNNEL_CONNECTION_FAILED) from remote VM browser.",
            "https://ks.vikaspedia.in/": "Unreachable / timed out from remote VM browser.",
            "https://jkaacl.jk.gov.in/": "Blocked by TLS certificate error (net::ERR_CERT_COMMON_NAME_INVALID); not bypassed.",
        },
        "future_vlm_ocr_candidates": [
            "JKBOSE Classes I-X Kashmiri-medium PDFs (listed in scripts/kashmiri-school-textbooks.json; download from a network that can reach jkbose.jk.gov.in, then run Qwen2.5-VL / Qwen3-VL Nastaliq OCR on Modal GPU).",
            "Archive.org Aagarnamah (CC BY 4.0, https://archive.org/details/Aagarnamah).",
            "Archive.org Hatim's Tales Vol. 2 (1923, Public Domain, https://archive.org/details/in.ernet.dli.2015.31509).",
            "Archive.org Knowles 1885 Kashmiri Proverbs (Public Domain, https://archive.org/details/dictionaryofkash00knowrich).",
        ],
    }
    with open(os.path.join(OUT_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(f"ROUND 4 DONE: enwiki={len(en_rows)} cards ({len({r['title'] for r in en_rows})} articles) | wikt_forms={wikt_audit['rows']} rows (bad={wikt_audit['devanagari_hits']+wikt_audit['sharada_hits']+wikt_audit['other_indic_hits']+wikt_audit['r12a_forbidden_hits']+wikt_audit['non_ks_arabic_hits']+wikt_audit['detached_maddah_hits']+wikt_audit['bad_noon_ghunna_hits']+wikt_audit['non_nfc_rows']})")


if __name__ == "__main__":
    main()
