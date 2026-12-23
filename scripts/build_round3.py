"""Build, filter, strictly deduplicate, audit, and package Uqab 1.1 expansion_round3 JSONLs + manifest.json."""

from __future__ import annotations

import json
import os
import random
import re
import sys
from collections import Counter
from typing import Any

sys.path.insert(0, "/home/antigravity/scratch")
from ks_validator import (
    ExclusionIndex,
    audit_ks_text,
    dedup_key,
    exact_key,
    is_clean_ks_arab,
    normalize_ks_text,
    summarize_file,
)

RAW_DIR = "/home/antigravity/scratch/raw"
EXC_DIR = "/home/antigravity/scratch/exclusions"
OUT_DIR = "/home/antigravity/data/uqab_11/expansion_round3"

SYSTEM_PROMPT = (
    "تُہۍ چھِو اَکھ مٲہِر، قُدرَتی تہٕ صٲف کٲشُر اے آی مَدَدگار۔ "
    "صِرِف صَحیٖح تہٕ مِعیٲری کٲشِرؠ فارَسی عَرَبی رَسمُ الخط (r12a) مَنٛز جَواب دیِو۔"
)


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Loading strict ExclusionIndex (uqab_v1 + nawabhussain + injilashah + koshur_eval + cipher_eval + FLORES-200)...")
    exc = ExclusionIndex()
    exc.load_exclusions(EXC_DIR)
    print(f"ExclusionIndex loaded: train_exact={len(exc.train_exact)}, train_skel={len(exc.train_skel)}, "
          f"eval_exact={len(exc.eval_exact)}, eval_ngrams={len(exc.eval_ngrams)}")

    rejects: Counter = Counter()
    seen_cpt_exact: set[str] = set()
    seen_cpt_skel: set[str] = set()
    seen_para_exact: set[str] = set()
    seen_para_skel: set[str] = set()
    seen_lex_exact: set[str] = set()
    seen_lex_skel: set[str] = set()

    wiki_cards_rows: list[dict[str, Any]] = []
    sci_cards_rows: list[dict[str, Any]] = []
    cpt_rows: list[dict[str, Any]] = []
    para_rows: list[dict[str, Any]] = []
    lex_rows: list[dict[str, Any]] = []
    sft_rows: list[dict[str, Any]] = []

    def check_and_record_text(
        raw_text: str,
        src: str,
        min_words: int = 3,
        min_mpw: float = 0.0,
        reject_urdu: int = 2,
        max_latin: float = 0.15,
        seen_e: set[str] | None = None,
        seen_s: set[str] | None = None,
    ) -> tuple[str | None, dict[str, Any]]:
        txt = normalize_ks_text(raw_text)
        ok, reason, audit = is_clean_ks_arab(
            txt,
            min_words=min_words,
            min_marks_per_word=min_mpw,
            max_latin_ratio=max_latin,
            reject_urdu_hits=reject_urdu,
        )
        if not ok:
            rejects[f"{src}:{reason}"] += 1
            return None, {}
        ov = exc.check_overlap(txt)
        if ov:
            rejects[f"{src}:overlap_{ov}"] += 1
            return None, {}
        ek = exact_key(txt)
        sk = dedup_key(txt)
        if seen_e is not None and ek in seen_e:
            rejects[f"{src}:dup_internal_exact"] += 1
            return None, {}
        if seen_s is not None and sk in seen_s:
            rejects[f"{src}:dup_internal_skel"] += 1
            return None, {}
        if seen_e is not None:
            seen_e.add(ek)
        if seen_s is not None:
            seen_s.add(sk)
        return txt, audit

    # ------------------------------------------------------------------
    # 1. ks.wikipedia.org BODY SECTIONS (after exintro lead) — CC BY-SA 4.0
    # ------------------------------------------------------------------
    wiki_body_path = os.path.join(RAW_DIR, "ks_wiki_body_sections.jsonl")
    if os.path.exists(wiki_body_path):
        seen_wiki_e: set[str] = set()
        seen_wiki_s: set[str] = set()
        with open(wiki_body_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                txt, audit = check_and_record_text(
                    r["text"], "kswiki_body", min_words=5, min_mpw=0.20, reject_urdu=2, max_latin=0.15,
                    seen_e=seen_wiki_e, seen_s=seen_wiki_s,
                )
                if not txt:
                    continue
                title = normalize_ks_text(r["title"])
                section = normalize_ks_text(r["section"])
                # Validate title/section strings too so NO bad char slips into SFT prompt!
                ok_t, _, _ = is_clean_ks_arab(title, min_words=1, reject_urdu_hits=None, max_latin_ratio=0.4)
                ok_s, _, _ = is_clean_ks_arab(section, min_words=1, reject_urdu_hits=None, max_latin_ratio=0.4)
                if not (ok_t and ok_s):
                    title_clean = r["title"] if is_clean_ks_arab(normalize_ks_text(r["title"]), min_words=1, reject_urdu_hits=None, max_latin_ratio=1.0)[0] else ""
                    if not title_clean:
                        rejects["kswiki_body:bad_title_script"] += 1
                        continue
                    section = ""
                else:
                    title_clean = title
                tier = "gold" if audit["marks_per_word"] >= 0.8 else "silver"
                card = {
                    "title": title_clean,
                    "section": section,
                    "text": txt,
                    "categories": r.get("categories", []),
                    "word_count": audit["word_count"],
                    "marks_per_word": audit["marks_per_word"],
                    "tier": tier,
                    "revid": r["revid"],
                    "source_url": r["source_url"],
                    "source": "ks.wikipedia.org:body_sections",
                    "license": "CC BY-SA 4.0",
                }
                wiki_cards_rows.append(card)
                # Add to CPT deduped
                ek, sk = exact_key(txt), dedup_key(txt)
                if ek not in seen_cpt_exact and sk not in seen_cpt_skel:
                    seen_cpt_exact.add(ek)
                    seen_cpt_skel.add(sk)
                    cpt_rows.append({
                        "text": txt,
                        "title": title_clean,
                        "section": section,
                        "word_count": audit["word_count"],
                        "marks_per_word": audit["marks_per_word"],
                        "tier": tier,
                        "source_url": r["source_url"],
                        "source": "ks.wikipedia.org:body_sections",
                        "license": "CC BY-SA 4.0",
                    })
                # Add grounded SFT knowledge card for substantial well-vocalized paragraphs
                if 12 <= audit["word_count"] <= 260 and audit["marks_per_word"] >= 0.45:
                    q = f"'{title_clean}' مَنٛز '{section}' بابت کیاہ زانٛکٲری چھِ؟" if section else f"'{title_clean}' بابت زانٛکٲری دیِو۔"
                    sft_rows.append({
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": q},
                            {"role": "assistant", "content": txt},
                        ],
                        "source": "ks.wikipedia.org:body_sections",
                        "task": "wiki_body_qa",
                        "tier": tier,
                        "source_url": r["source_url"],
                        "license": "CC BY-SA 4.0",
                    })

    # ------------------------------------------------------------------
    # 2. ks.wikipedia.org KASHMIR SCIENTISTS & INVENTIONS spotlight cards
    # ------------------------------------------------------------------
    sci_path = os.path.join(RAW_DIR, "ks_wiki_sci_inventions.jsonl")
    if os.path.exists(sci_path):
        with open(sci_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                clean_secs = []
                for sec in r.get("body_sections", []):
                    t_s, a_s = check_and_record_text(
                        sec["text"], "kswiki_sci_inv", min_words=4, min_mpw=0.0, reject_urdu=2, max_latin=0.2
                    )
                    if t_s:
                        clean_secs.append({
                            "section": normalize_ks_text(sec["section"]),
                            "text": t_s,
                            "word_count": a_s["word_count"],
                            "marks_per_word": a_s["marks_per_word"],
                            "source_url": sec["source_url"],
                        })
                # Include lead metadata only if clean AND not duplicate (note: leads already in v1 so track separately!)
                if clean_secs:
                    sci_cards_rows.append({
                        "title": normalize_ks_text(r["title"]),
                        "matched_categories": r.get("matched_categories", []),
                        "all_categories": r.get("all_categories", []),
                        "body_sections": clean_secs,
                        "revid": r["revid"],
                        "source_url": r["source_url"],
                        "source": "ks.wikipedia.org:kashmir_scientists_inventions",
                        "license": "CC BY-SA 4.0",
                    })

    # ------------------------------------------------------------------
    # 3. Krish187653/rasa-kashmiri-codemixing-transliterations (ai4bharat/Rasa, CC-BY 4.0)
    # ------------------------------------------------------------------
    for sp in ["train", "test"]:
        rasa_path = os.path.join(RAW_DIR, "rasa_ks", "data", "audited_complete", f"{sp}.jsonl")
        if not os.path.exists(rasa_path):
            continue
        with open(rasa_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                # ONLY take clean Kashmiri Perso-Arabic `text` field (IGNORE Devanagari/Indic translit cols!)
                raw_t = r.get("text") or ""
                txt, audit = check_and_record_text(
                    raw_t, "rasa_ks", min_words=4, min_mpw=0.25, reject_urdu=2, max_latin=0.05,
                    seen_e=seen_cpt_exact, seen_s=seen_cpt_skel,
                )
                if not txt:
                    continue
                tier = "gold" if audit["marks_per_word"] >= 0.8 else "silver"
                cpt_rows.append({
                    "text": txt,
                    "word_count": audit["word_count"],
                    "marks_per_word": audit["marks_per_word"],
                    "tier": tier,
                    "source_url": f"https://huggingface.co/datasets/Krish187653/rasa-kashmiri-codemixing-transliterations",
                    "source": f"ai4bharat_rasa_ks_mirror:{sp}",
                    "license": "CC-BY 4.0",
                })

    # ------------------------------------------------------------------
    # 4. ai4bharat/IndicCorpV2 data/ks.txt (CC-0 per dataset card)
    # ------------------------------------------------------------------
    ic_path = os.path.join(RAW_DIR, "indiccorp_v2", "data", "ks.txt")
    if os.path.exists(ic_path):
        with open(ic_path, encoding="utf-8") as f:
            for line in f:
                txt, audit = check_and_record_text(
                    line, "indiccorp_v2_ks", min_words=5, min_mpw=0.35, reject_urdu=2, max_latin=0.10,
                    seen_e=seen_cpt_exact, seen_s=seen_cpt_skel,
                )
                if not txt:
                    continue
                tier = "gold" if audit["marks_per_word"] >= 0.8 else "silver"
                cpt_rows.append({
                    "text": txt,
                    "word_count": audit["word_count"],
                    "marks_per_word": audit["marks_per_word"],
                    "tier": tier,
                    "source_url": "https://huggingface.co/datasets/ai4bharat/IndicCorpV2/blob/main/data/ks.txt",
                    "source": "ai4bharat/IndicCorpV2:kas_Arab",
                    "license": "CC0-1.0",
                })

    # ------------------------------------------------------------------
    # 5. google/smol smolsent (CC-BY 4.0) — human-translated EN<->KS sentences
    # ------------------------------------------------------------------
    smolsent_path = os.path.join(RAW_DIR, "smol", "smolsent", "en_ks.jsonl")
    if os.path.exists(smolsent_path):
        with open(smolsent_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                en = (r.get("src") or "").strip()
                ks, audit = check_and_record_text(
                    r.get("trg") or "", "google_smol_smolsent", min_words=3, min_mpw=0.0, reject_urdu=2, max_latin=0.10,
                    seen_e=seen_para_exact, seen_s=seen_para_skel,
                )
                if not ks or not en:
                    continue
                tier = "gold" if audit["marks_per_word"] >= 0.8 else "silver"
                row = {
                    "english": en,
                    "kashmiri": ks,
                    "word_count": audit["word_count"],
                    "marks_per_word": audit["marks_per_word"],
                    "tier": tier,
                    "source_url": "https://huggingface.co/datasets/google/smol/blob/main/smolsent/en_ks.jsonl",
                    "source": "google/smol:smolsent_en_ks",
                    "license": "CC-BY 4.0",
                }
                para_rows.append(row)
                sft_rows.append({
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": f"Translate into natural Kashmiri:\n{en}"},
                        {"role": "assistant", "content": ks},
                    ],
                    "source": "google/smol:smolsent_en_ks",
                    "task": "en_to_ks",
                    "tier": tier,
                    "source_url": row["source_url"],
                    "license": "CC-BY 4.0",
                })
                sft_rows.append({
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": f"Translate into English:\n{ks}"},
                        {"role": "assistant", "content": en},
                    ],
                    "source": "google/smol:smolsent_en_ks",
                    "task": "ks_to_en",
                    "tier": tier,
                    "source_url": row["source_url"],
                    "license": "CC-BY 4.0",
                })

    # ------------------------------------------------------------------
    # 6. google/smol gatitos (CC-BY 4.0) — human-translated lexicon/phrases
    # ------------------------------------------------------------------
    gat_path = os.path.join(RAW_DIR, "smol", "gatitos", "en_ks.jsonl")
    if os.path.exists(gat_path):
        with open(gat_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                en = (r.get("src") or "").strip()
                if not en:
                    continue
                for trg in (r.get("trgs") or []):
                    ks, audit = check_and_record_text(
                        trg, "google_smol_gatitos", min_words=1, min_mpw=0.0, reject_urdu=1, max_latin=0.05,
                        seen_e=seen_lex_exact, seen_s=seen_lex_skel,
                    )
                    if not ks:
                        continue
                    lex_rows.append({
                        "kashmiri": ks,
                        "definition_en": en,
                        "word_count": audit["word_count"],
                        "marks_per_word": audit["marks_per_word"],
                        "tier": "gold" if audit["marks_per_word"] >= 0.8 else "silver",
                        "source_url": "https://huggingface.co/datasets/google/smol/blob/main/gatitos/en_ks.jsonl",
                        "source": "google/smol:gatitos_en_ks",
                        "license": "CC-BY 4.0",
                    })

    # ------------------------------------------------------------------
    # 7. openlanguagedata/oldi_seed (CC BY-SA 4.0) aligned EN<->KS
    # ------------------------------------------------------------------
    oldi_ks = os.path.join(RAW_DIR, "oldi_seed", "seed", "kas_Arab.jsonl")
    oldi_en = os.path.join(RAW_DIR, "oldi_seed", "seed", "eng_Latn.jsonl")
    if os.path.exists(oldi_ks) and os.path.exists(oldi_en):
        en_by_id: dict[str, str] = {}
        with open(oldi_en, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                en_by_id[str(r.get("id"))] = (r.get("text") or "").strip()
        with open(oldi_ks, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                ks, audit = check_and_record_text(
                    r.get("text") or "", "oldi_seed_kas_Arab", min_words=4, min_mpw=0.0, reject_urdu=2, max_latin=0.15,
                    seen_e=seen_para_exact, seen_s=seen_para_skel,
                )
                if not ks:
                    continue
                en = en_by_id.get(str(r.get("id")), "")
                tier = "gold" if audit["marks_per_word"] >= 0.8 else "silver"
                surl = r.get("url") or "https://huggingface.co/datasets/openlanguagedata/oldi_seed/blob/main/seed/kas_Arab.jsonl"
                if en:
                    para_rows.append({
                        "english": en,
                        "kashmiri": ks,
                        "word_count": audit["word_count"],
                        "marks_per_word": audit["marks_per_word"],
                        "tier": tier,
                        "source_url": surl,
                        "source": "openlanguagedata/oldi_seed:kas_Arab",
                        "license": "CC BY-SA 4.0",
                    })
                    sft_rows.append({
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": f"Translate into natural Kashmiri:\n{en}"},
                            {"role": "assistant", "content": ks},
                        ],
                        "source": "openlanguagedata/oldi_seed:kas_Arab",
                        "task": "en_to_ks",
                        "tier": tier,
                        "source_url": surl,
                        "license": "CC BY-SA 4.0",
                    })
                # Also add unique clean sentences to CPT
                ek, sk = exact_key(ks), dedup_key(ks)
                if ek not in seen_cpt_exact and sk not in seen_cpt_skel:
                    seen_cpt_exact.add(ek)
                    seen_cpt_skel.add(sk)
                    cpt_rows.append({
                        "text": ks,
                        "word_count": audit["word_count"],
                        "marks_per_word": audit["marks_per_word"],
                        "tier": tier,
                        "source_url": surl,
                        "source": "openlanguagedata/oldi_seed:kas_Arab",
                        "license": "CC BY-SA 4.0",
                    })

    # ------------------------------------------------------------------
    # 8. Optional en.wiktionary extra & Tatoeba (if present)
    # ------------------------------------------------------------------
    wikt_path = os.path.join(RAW_DIR, "en_wiktionary_extra.jsonl")
    if os.path.exists(wikt_path):
        with open(wikt_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("kind") == "usage_example":
                    ks, audit = check_and_record_text(
                        r.get("kashmiri", ""), "en_wikt_ux", min_words=2, min_mpw=0.0, reject_urdu=1, max_latin=0.1,
                        seen_e=seen_para_exact, seen_s=seen_para_skel,
                    )
                    en = (r.get("english") or "").strip()
                    if ks and en:
                        para_rows.append({
                            "english": en, "kashmiri": ks, "word_count": audit["word_count"],
                            "marks_per_word": audit["marks_per_word"], "tier": "gold",
                            "source_url": r["source_url"], "source": r["source"], "license": r["license"],
                        })
                        sft_rows.append({
                            "messages": [
                                {"role": "system", "content": SYSTEM_PROMPT},
                                {"role": "user", "content": f"Translate into natural Kashmiri:\n{en}"},
                                {"role": "assistant", "content": ks},
                            ],
                            "source": r["source"], "task": "en_to_ks", "tier": "gold",
                            "source_url": r["source_url"], "license": r["license"],
                        })
                else:
                    ks, audit = check_and_record_text(
                        r.get("kashmiri", ""), "en_wikt_forms", min_words=1, min_mpw=0.0, reject_urdu=1, max_latin=0.1,
                        seen_e=seen_lex_exact, seen_s=seen_lex_skel,
                    )
                    en = (r.get("english") or "").strip()
                    if ks and en:
                        lex_rows.append({
                            "kashmiri": ks, "definition_en": en, "word_count": audit["word_count"],
                            "marks_per_word": audit["marks_per_word"], "tier": "gold",
                            "categories": r.get("categories", []),
                            "source_url": r["source_url"], "source": r["source"], "license": r["license"],
                        })

    tat_path = os.path.join(RAW_DIR, "tatoeba_kas.jsonl")
    if os.path.exists(tat_path):
        with open(tat_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                ks, audit = check_and_record_text(
                    r.get("kashmiri", ""), "tatoeba_kas", min_words=2, min_mpw=0.0, reject_urdu=1, max_latin=0.1,
                    seen_e=seen_para_exact, seen_s=seen_para_skel,
                )
                en = (r.get("english") or "").strip()
                if ks and en:
                    para_rows.append({
                        "english": en, "kashmiri": ks, "word_count": audit["word_count"],
                        "marks_per_word": audit["marks_per_word"],
                        "tier": "gold" if audit["marks_per_word"] >= 0.8 else "silver",
                        "source_url": r["source_url"], "source": r["source"], "license": r["license"],
                    })

    # ------------------------------------------------------------------
    # Write JSONLs
    # ------------------------------------------------------------------
    outputs = {
        "wiki_body_knowledge_cards.jsonl": (wiki_cards_rows, lambda r: r["text"]),
        "wiki_kashmir_scientists_inventions.jsonl": (sci_cards_rows, lambda r: [s["text"] for s in r["body_sections"]]),
        "cpt_new_ks_arab.jsonl": (cpt_rows, lambda r: r["text"]),
        "parallel_new_en_ks.jsonl": (para_rows, lambda r: r["kashmiri"]),
        "lexicon_new_ks_arab.jsonl": (lex_rows, lambda r: r["kashmiri"]),
        "sft_new_ks_arab.jsonl": (sft_rows, lambda r: [m["content"] for m in r["messages"] if m["role"] == "assistant"]),
    }

    audit_summary = {}
    for fname, (rows, extractor) in outputs.items():
        path = os.path.join(OUT_DIR, fname)
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        stats = summarize_file(path, extractor)
        audit_summary[fname] = stats
        print(f"WROTE {fname}: rows={stats['rows']}, words={stats['total_kashmiri_words']}, "
              f"mpw={stats['avg_marks_per_word']}, bad_chars="
              f"{stats['devanagari_hits']+stats['sharada_hits']+stats['other_indic_hits']+stats['r12a_forbidden_hits']+stats['non_ks_arabic_hits']+stats['detached_maddah_hits']+stats['bad_noon_ghunna_hits']+stats['non_nfc_rows']}")

    manifest = {
        "round": "expansion_round3",
        "output_dir": OUT_DIR,
        "script_standard": "ks-Arab (r12a v32, NFC, zero Devanagari/Sharada/other Indic/r12a-forbidden/non-KS Arabic/bad noon ghunna/detached U+0653)",
        "exclusions_loaded": dict(exc.counts),
        "files": audit_summary,
        "rejected_counts": dict(rejects.most_common()),
        "rejected_or_skipped_external_sources": {
            "humairmunirawn/aya-kashmiri-only": "SKIPPED after spot-check: severe MT corruption (e.g., '١ - چُھٹ برازیل', '1،83 ملیننننن', 'وَہراتھ'), no license tag.",
            "Rutts07/mgap-kas_Arab": "SKIPPED after spot-check: broken MT (proper noun 'Hell' mistranslated as 'جہنمُک عذاب', Urdu 'بھی').",
            "ai4bharat/sangraha/verified/kas": "SKIPPED after spot-check: non-Kashmiri junk (legacy font Latin gibberish 'keÀes', Hindi lyrics, Devanagari).",
            "Faizaniqbal/koshur-synthocr": "SKIPPED per open-license requirement: no license declared in dataset card.",
            "humair025/KashmiriSpeech-IndicVoices": "SKIPPED: no README/license declared, huge audio shards.",
            "HuggingFaceFW/fineweb-2/kas_Arab": "DEFERRED: only 264 rows (mostly ks.wikipedia duplicates + gotquestions.org mixed-script pages; ~60 newschecker.in / 9 vikaspedia.in).",
            "jkbose.jk.gov.in": "UNREACHABLE from this VM (connection timed out).",
            "HF_TOKEN gated targets": [
                "ai4bharat/BPCC",
                "ai4bharat/Rasa (direct; CC-BY 4.0 mirror Krish187653/rasa-kashmiri-codemixing-transliterations WAS ingested)",
                "ai4bharat/IndicVoices",
                "ai4bharat/IN22-Gen & IN22-Conv",
                "Omarrran/* (manual gating)",
                "SMUQamar/Kashmiri-English-Dataset-270K (manual gating)",
            ],
        },
        "overlap_verification": {
            "checked_against": [
                "Sameer0313/uqab-11-kashmiri-perso-arabic (52,508 rows)",
                "nawabhussain/Kashmiri-Language-Corpus (47,344 rows)",
                "injilashah/Kashmiri-language-text-dataset (kashmiri_zabaan.csv + wordphonemes-meaning.csv)",
                "Sameer0313/koshur-eval-v1-ks-arab (945 eval items)",
                "sameerahmad86232/cipher eval sets (ud-kashmiri-zaan, opus-en-ks eval, heldout grammar)",
                "FLORES-200 kas_Arab (dev 997 + devtest 1,012 = 2,009 sentences)",
            ],
            "overlap_rows_in_outputs": 0,
        },
    }
    mpath = os.path.join(OUT_DIR, "manifest.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(f"WROTE manifest.json -> {mpath}")

    # Honest 10-row random spot-check per non-empty file!
    print("\n================ SPOT CHECK (10 RANDOM ROWS PER FILE) ================")
    rng = random.Random(42)
    for fname, (rows, extractor) in outputs.items():
        if not rows:
            continue
        sample = rng.sample(rows, min(10, len(rows)))
        print(f"\n--- {fname} (showing {len(sample)}/{len(rows)}) ---")
        for i, r in enumerate(sample, 1):
            src = r.get("source", "")
            lic = r.get("license", "")
            txt = extractor(r)
            if isinstance(txt, list):
                txt = " | ".join(txt[:2])
            if fname == "parallel_new_en_ks.jsonl":
                print(f"  {i:2d}. [{src} | {lic}] EN: {r['english'][:70]} => KS: {r['kashmiri'][:90]}")
            elif fname == "lexicon_new_ks_arab.jsonl":
                print(f"  {i:2d}. [{src} | {lic}] KS: {r['kashmiri'][:40]} => EN: {r['definition_en'][:70]}")
            elif fname == "wiki_body_knowledge_cards.jsonl":
                print(f"  {i:2d}. [{r['title']} § {r['section']} | mpw={r['marks_per_word']}] {txt[:120]}")
            elif fname == "sft_new_ks_arab.jsonl":
                u = r["messages"][1]["content"].replace("\n", " ")[:70]
                a = r["messages"][2]["content"].replace("\n", " ")[:90]
                print(f"  {i:2d}. [{r['task']} | {src}] U: {u} => A: {a}")
            else:
                print(f"  {i:2d}. [{src} | {lic}] {txt[:130]}")


if __name__ == "__main__":
    main()
