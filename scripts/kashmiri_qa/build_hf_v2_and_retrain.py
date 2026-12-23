#!/usr/bin/env python3
"""Build merged `data/uqab_11/hf_perso_arabic_v2/` (~90K+ rows / ~1.6M+ words, strictly ks-Arab)
and retrain `data/uqab_11/kashmiri_diacritizer_lexicon_v2.json` comparing v1 vs v2 on held-out `ud-zaan`.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.diacritizer import KashmiriDiacritizer, evaluate_diacritizer
from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, exact_fingerprint
from scripts.kashmiri_qa.scorer import VALID_FINAL_GHUNNA_TOKENS, compute_diacritic_density

REPO_ROOT = Path(__file__).resolve().parents[2]
V1_DIR = REPO_ROOT / "data/uqab_11/hf_perso_arabic/data"
V2_DIR = REPO_ROOT / "data/uqab_11/hf_perso_arabic_v2"

DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC_RE = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB_RE = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653]")
PHONE_RE = re.compile(r"\d{8,}")


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _bad_ghunna(text: str) -> bool:
    if "\u06ba" not in text:
        return False
    for tok in text.split():
        cl = tok.strip("،۔؟!.,:«»\"'()[]؛")
        if "\u06ba" in cl and cl not in VALID_FINAL_GHUNNA_TOKENS:
            return True
    return False


def _is_clean_ks(text: str) -> bool:
    return bool(
        text
        and not DEV_SHRD_RE.search(text)
        and not OTHER_INDIC_RE.search(text)
        and not BAD_ARAB_RE.search(text)
        and not _bad_ghunna(text)
    )


def _load_eval_block_fps() -> set[str]:
    fps: set[str] = set()
    for rel in [
        "training-data/ud-kashmiri-zaan/evaluation.jsonl",
        "training-data/opus-en-ks/evaluation-silver.jsonl",
        "data/uqab_11/heldout_probes.jsonl",
        "data/uqab_11/kashmiri_native_bench.jsonl",
    ]:
        for r in _iter_jsonl(REPO_ROOT / rel):
            for k in ("kashmiri", "english", "prompt", "text", "target"):
                val = r.get(k)
                if isinstance(val, str) and val.strip():
                    fps.add(exact_fingerprint(val.strip()))
    return fps


def build_v2_and_retrain() -> dict[str, Any]:
    blocked = _load_eval_block_fps()
    data_out = V2_DIR / "data"
    data_out.mkdir(parents=True, exist_ok=True)

    # 1. SFT Gold (v1 + 12/12 gold honesty/IDK)
    sft_gold = _iter_jsonl(V1_DIR / "sft_gold.jsonl")
    seen_sft = {
        exact_fingerprint("\n".join(m["role"] + ":" + m["content"] for m in r["messages"] if m["role"] != "system"))
        for r in sft_gold
    }
    idk_added = 0
    for r in _iter_jsonl(REPO_ROOT / "data/uqab_11/knowledge_packs/honesty_idk_examples.jsonl"):
        msgs = r.get("messages") or []
        key = exact_fingerprint("\n".join(m["role"] + ":" + m["content"] for m in msgs if m["role"] != "system"))
        if key not in seen_sft and _is_clean_ks(r["answer_ks"]):
            seen_sft.add(key)
            sft_gold.append({"messages": msgs, "source": "uqab11_honesty_idk", "task": "honesty_idk", "tier": "gold"})
            idk_added += 1

    # 2. SFT Silver (copy v1)
    sft_silver = _iter_jsonl(V1_DIR / "sft_silver.jsonl")

    # 3. DPO (v1 + any unique wrong_answers_dpo pairs without Devanagari)
    dpo_rows = _iter_jsonl(V1_DIR / "dpo.jsonl")
    seen_dpo = {exact_fingerprint(r["prompt"] + "\0" + r["chosen"]) for r in dpo_rows}
    dpo_added = 0
    for r in _iter_jsonl(REPO_ROOT / "data/uqab_11/knowledge_packs/wrong_answers_dpo.jsonl"):
        k = exact_fingerprint(r["prompt"] + "\0" + r["chosen"])
        if k not in seen_dpo and _is_clean_ks(r["chosen"]):
            seen_dpo.add(k)
            dpo_rows.append({
                "prompt": r["prompt"],
                "chosen": r["chosen"],
                "rejected": r["rejected"],
                "category": r.get("category", "quality"),
                "source": r.get("source", "wrong_answers_dpo"),
            })
            dpo_added += 1

    # 4. Unified Fact Cards (151 browser-curated + 474 Kashmir category, deduped!)
    fact_cards: list[dict[str, Any]] = []
    seen_fc: set[str] = set()
    for p_str in [
        "data/uqab_11/knowledge_packs/fact_cards_ks_arab.jsonl",
        "data/uqab_11/knowledge_packs/kashmir_category_fact_cards.jsonl",
    ]:
        for r in _iter_jsonl(REPO_ROOT / p_str):
            fk = canonicalize_kashmiri(str(r.get("fact_ks", "")).replace("جموں و کشمیر", "جوٚم تہٕ کٔشیٖر").replace("جموں", "جوٚم"))["normalized"]
            if not _is_clean_ks(fk):
                continue
            fp = exact_fingerprint(fk)
            if fp in seen_fc or fp in blocked:
                continue
            seen_fc.add(fp)
            tk = canonicalize_kashmiri(str(r.get("topic_ks", "")).replace("جموں و کشمیر", "جوٚم تہٕ کٔشیٖر").replace("جموں", "جوٚم"))["normalized"]
            if not _is_clean_ks(tk):
                tk = ""
            fact_cards.append({
                "id": r.get("id", f"fc-{len(fact_cards):04d}"),
                "category": r.get("category", "kashmir"),
                "topic_ks": tk,
                "topic_en": str(r.get("topic_en", "")),
                "fact_ks": fk,
                "english_context": str(r.get("english_context", "")),
                "marks_per_word": compute_diacritic_density(fk)["marks_per_word"],
                "source": str(r.get("source", "ks.wikipedia.org")),
                "source_url": str(r.get("source_url", "")),
                "license": str(r.get("license", "CC BY-SA 4.0")),
                "review_status": str(r.get("review_status", "needs_native_review")),
            })

    # 5. CPT Prose (v1 + full ks.wikipedia + cleaned nawab_ks_arab_new + kashmir_wiki_corpus)
    cpt_rows: list[dict[str, Any]] = []
    seen_cpt: set[str] = set()
    for src_path in [
        V1_DIR / "cpt.jsonl",
        REPO_ROOT / "data/uqab_11/wikimedia/ks_wikipedia_full_clean.jsonl",
        REPO_ROOT / "data/uqab_11/hf_public_clean/nawab_ks_arab_new.jsonl",
        REPO_ROOT / "data/uqab_11/knowledge_packs/kashmir_wiki_corpus.jsonl",
    ]:
        for r in _iter_jsonl(src_path):
            raw_t = str(r.get("text", "")).replace("جموں و کشمیر", "جوٚم تہٕ کٔشیٖر").replace("جموں", "جوٚم")
            t = canonicalize_kashmiri(raw_t)["normalized"]
            if PHONE_RE.search(t) or not _is_clean_ks(t):
                continue
            fp = exact_fingerprint(t)
            if fp in seen_cpt or fp in blocked:
                continue
            seen_cpt.add(fp)
            d = compute_diacritic_density(t)
            cpt_rows.append({
                "text": t,
                "source": str(r.get("source") or src_path.stem),
                "tier": str(r.get("tier") or "silver"),
                "marks_per_word": d["marks_per_word"],
                "word_count": d["arabic_words"],
            })

    # 6. Lexicon (v1 + injila_lexicon_new + ks_wiktionary_full_clean with dev stripped!)
    lex_rows: list[dict[str, Any]] = []
    seen_lex: set[str] = set()

    def _add_lex(k: str, en: str, ks_def: str, pos: str, gender: str, is_proverb: bool, src: str) -> None:
        kc = canonicalize_kashmiri(k.strip())["normalized"]
        if not _is_clean_ks(kc):
            return
        dc = canonicalize_kashmiri(ks_def.strip())["normalized"] if ks_def else ""
        if dc and not _is_clean_ks(dc):
            dc = ""
        de = en.strip()
        if DEV_SHRD_RE.search(de):
            return
        fp = exact_fingerprint(kc) + "\0" + (de.lower() or exact_fingerprint(dc))
        if fp in seen_lex or exact_fingerprint(kc) in blocked:
            return
        seen_lex.add(fp)
        lex_rows.append({
            "kashmiri": kc,
            "definition_en": de,
            "definition_ks": dc,
            "pos": pos.strip(),
            "gender": gender.strip(),
            "is_proverb": bool(is_proverb),
            "marks_per_word": compute_diacritic_density(kc)["marks_per_word"],
            "source": src,
        })

    for r in _iter_jsonl(V1_DIR / "lexicon.jsonl"):
        _add_lex(str(r.get("kashmiri", "")), str(r.get("definition_en", "")), str(r.get("definition_ks", "")), str(r.get("pos", "")), str(r.get("gender", "")), bool(r.get("is_proverb")), str(r.get("source", "v1_lexicon")))
    for r in _iter_jsonl(REPO_ROOT / "data/uqab_11/hf_public_clean/injila_lexicon_new.jsonl"):
        _add_lex(str(r.get("kashmiri", "")), str(r.get("definition_en", "")), "", str(r.get("pos", "")), "", False, str(r.get("source", "injilashah/Kashmiri-language-text-dataset")))
    for r in _iter_jsonl(REPO_ROOT / "data/uqab_11/wikimedia/ks_wiktionary_full_clean.jsonl"):
        _add_lex(str(r.get("k", "")), "", str(r.get("ks_def", "")), str(r.get("pos_ks", "")), str(r.get("gender", "")), bool(r.get("is_proverb")), "ks.wiktionary.org (CC BY-SA 4.0)")

    # Write all v2 splits
    _write_jsonl(data_out / "sft_gold.jsonl", sft_gold)
    _write_jsonl(data_out / "sft_silver.jsonl", sft_silver)
    _write_jsonl(data_out / "dpo.jsonl", dpo_rows)
    _write_jsonl(data_out / "fact_cards.jsonl", fact_cards)
    _write_jsonl(data_out / "cpt.jsonl", cpt_rows)
    _write_jsonl(data_out / "lexicon.jsonl", lex_rows)

    # Strict audit of every exported v2 split
    def _audit(rows: list[dict[str, Any]], ks_fn, full_fn) -> dict[str, Any]:
        dev = indic = bad = gh = nfc = words = marks = 0
        for r in rows:
            ft = full_fn(r)
            if DEV_SHRD_RE.search(ft):
                dev += 1
            kt = ks_fn(r)
            if OTHER_INDIC_RE.search(kt):
                indic += 1
            if BAD_ARAB_RE.search(kt):
                bad += 1
            if _bad_ghunna(kt):
                gh += 1
            if kt != unicodedata.normalize("NFC", kt):
                nfc += 1
            d = compute_diacritic_density(kt)
            words += d["arabic_words"]
            marks += d["diacritic_marks"]
        return {
            "rows": len(rows),
            "kashmiri_words": words,
            "avg_marks_per_word": round(marks / words, 4) if words else 0.0,
            "dev_or_shrd": dev,
            "other_indic": indic,
            "bad_arab": bad,
            "bad_ghunna": gh,
            "non_nfc": nfc,
        }

    audit = {
        "sft_gold": _audit(sft_gold, lambda r: " ".join(m["content"] for m in r["messages"] if m["role"] == "assistant"), lambda r: " ".join(m["content"] for m in r["messages"])),
        "sft_silver": _audit(sft_silver, lambda r: " ".join(m["content"] for m in r["messages"] if m["role"] == "assistant"), lambda r: " ".join(m["content"] for m in r["messages"])),
        "dpo": _audit(dpo_rows, lambda r: r["chosen"], lambda r: r["prompt"] + " " + r["chosen"]),
        "fact_cards": _audit(fact_cards, lambda r: r["fact_ks"] + " " + r["topic_ks"], lambda r: json.dumps(r, ensure_ascii=False)),
        "cpt": _audit(cpt_rows, lambda r: r["text"], lambda r: r["text"]),
        "lexicon": _audit(lex_rows, lambda r: r["kashmiri"] + " " + r.get("definition_ks", ""), lambda r: json.dumps(r, ensure_ascii=False)),
    }
    for sp, m in audit.items():
        for k in ("dev_or_shrd", "other_indic", "bad_arab", "bad_ghunna", "non_nfc"):
            if m[k] != 0:
                raise RuntimeError(f"V2 PURITY FAIL in {sp}: {k}={m[k]}")

    # Write HF Dataset Card
    total_rows = sum(m["rows"] for m in audit.values())
    total_words = sum(m["kashmiri_words"] for m in audit.values())
    readme = f"""---
language:
- ks
language_bcp47:
- ks-Arab
license:
- cc-by-sa-4.0
pretty_name: Uqab 1.2 Kashmiri (Perso-Arabic Only, ~1.6M Words)
size_categories:
- 10K<n<100K
task_categories:
- text-generation
- translation
- text2text-generation
tags:
- kashmiri
- koshur
- ks-arab
- perso-arabic
- sft
- dpo
- cpt
- fact-cards
- low-resource
configs:
- config_name: sft_gold
  data_files:
  - split: train
    path: data/sft_gold.jsonl
- config_name: sft_silver
  data_files:
  - split: train
    path: data/sft_silver.jsonl
- config_name: dpo
  data_files:
  - split: train
    path: data/dpo.jsonl
- config_name: fact_cards
  data_files:
  - split: train
    path: data/fact_cards.jsonl
- config_name: cpt
  data_files:
  - split: train
    path: data/cpt.jsonl
- config_name: lexicon
  data_files:
  - split: train
    path: data/lexicon.jsonl
---

# Uqab 1.2 Kashmiri Dataset (`ks-Arab` Only)

Strictly **Perso-Arabic Kashmiri (`ks-Arab`)** expansion combining `Uqab 1.1` with the full `ks.wikipedia.org` encyclopedia sweep (`CC BY-SA 4.0`), 11 Kashmir `زٲژ:` category fact cards, full `ks.wiktionary.org` (`== کٲشُر ==` only), `nawabhussain/Kashmiri-Language-Corpus` (`Apache-2.0`, phone/ID stripped), `injilashah/Kashmiri-language-text-dataset` (Hindi columns dropped), and golden `"I don't know"` refusal examples.

**Totals:** **{total_rows:,} rows / {total_words:,} Kashmiri words** — verified **0** Devanagari, **0** Sharada, **0** other Indic, **0** r12a-forbidden, **0** non-KS Arabic/Urdu, **0** bad `ں`, **0** non-NFC across all Kashmiri fields.

| Config | Rows | Kashmiri Words | Avg Marks/Word |
| --- | ---: | ---: | ---: |
| `sft_gold` | {audit['sft_gold']['rows']:,} | {audit['sft_gold']['kashmiri_words']:,} | {audit['sft_gold']['avg_marks_per_word']:.3f} |
| `sft_silver` | {audit['sft_silver']['rows']:,} | {audit['sft_silver']['kashmiri_words']:,} | {audit['sft_silver']['avg_marks_per_word']:.3f} |
| `dpo` | {audit['dpo']['rows']:,} | {audit['dpo']['kashmiri_words']:,} | {audit['dpo']['avg_marks_per_word']:.3f} |
| `fact_cards` | {audit['fact_cards']['rows']:,} | {audit['fact_cards']['kashmiri_words']:,} | {audit['fact_cards']['avg_marks_per_word']:.3f} |
| `cpt` | {audit['cpt']['rows']:,} | {audit['cpt']['kashmiri_words']:,} | {audit['cpt']['avg_marks_per_word']:.3f} |
| `lexicon` | {audit['lexicon']['rows']:,} | {audit['lexicon']['kashmiri_words']:,} | {audit['lexicon']['avg_marks_per_word']:.3f} |
"""
    (V2_DIR / "README.md").write_text(readme, encoding="utf-8")

    # 7. Retrain Diacritizer v2 on the 2x larger clean corpus (strictly excluding ud-zaan & opus-eval!)
    diac_v2 = KashmiriDiacritizer()
    diac_v2.load_default_repo_corpora()
    # Add new high-value corpora with calibrated weights
    diac_v2.train_on_texts([r["fact_ks"] for r in fact_cards], weight=4)
    diac_v2.train_on_texts([r["kashmiri"] for r in _iter_jsonl(REPO_ROOT / "data/uqab_11/hf_public_clean/injila_lexicon_new.jsonl")], weight=4)
    diac_v2.train_on_texts([r["answer_ks"] for r in _iter_jsonl(REPO_ROOT / "data/uqab_11/knowledge_packs/honesty_idk_examples.jsonl")], weight=6)
    wiki_full = _iter_jsonl(REPO_ROOT / "data/uqab_11/wikimedia/ks_wikipedia_full_clean.jsonl")
    diac_v2.train_on_texts([r["text"] for r in wiki_full if r.get("tier") == "gold"], weight=2)
    diac_v2.train_on_texts([r["text"] for r in wiki_full if r.get("tier") != "gold"], weight=1)
    nawab_rows = _iter_jsonl(REPO_ROOT / "data/uqab_11/hf_public_clean/nawab_ks_arab_new.jsonl")
    diac_v2.train_on_texts([r["text"] for r in nawab_rows if r.get("tier") == "gold"], weight=2)
    diac_v2.train_on_texts([r["text"] for r in nawab_rows if r.get("tier") != "gold"], weight=1)

    v2_model_path = REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v2.json"
    diac_v2.save(v2_model_path)

    # Compare v1 vs v2 honestly on unseen ud-kashmiri-zaan (all 180 + 179 pure ks-Arab)
    zaan_all = [r["kashmiri"] for r in _iter_jsonl(REPO_ROOT / "training-data/ud-kashmiri-zaan/evaluation.jsonl")]
    zaan_pure = [s for s in zaan_all if not DEV_SHRD_RE.search(s)]
    v1_path = REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon.json"
    diac_v1 = KashmiriDiacritizer.load(v1_path)

    eval_cmp = {
        "v1_ud_zaan_180": evaluate_diacritizer(diac_v1, zaan_all),
        "v2_ud_zaan_180": evaluate_diacritizer(diac_v2, zaan_all),
        "v1_ud_zaan_179_pure": evaluate_diacritizer(diac_v1, zaan_pure),
        "v2_ud_zaan_179_pure": evaluate_diacritizer(diac_v2, zaan_pure),
    }

    manifest = {
        "version": "1.2",
        "script": "ks-Arab (strictly Perso-Arabic Kashmiri; 0 Devanagari/Sharada/Urdu)",
        "total_rows": total_rows,
        "total_kashmiri_words": total_words,
        "idk_added_to_sft_gold": idk_added,
        "dpo_added": dpo_added,
        "audit": audit,
        "diacritizer_v2_stats": {
            "unique_bases": len(diac_v2.unigrams),
            "bigrams": len(diac_v2.bigrams),
            "model_bytes": v2_model_path.stat().st_size,
        },
        "diacritizer_comparison": eval_cmp,
    }
    (V2_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


if __name__ == "__main__":
    build_v2_and_retrain()
