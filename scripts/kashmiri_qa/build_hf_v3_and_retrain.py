#!/usr/bin/env python3
"""Build unified, FLORES+-decontaminated `data/uqab_11/hf_perso_arabic_v3/` (`~250K+` unique rows,
`~4.8M+` clean `ks-Arab` words) and retrain `kashmiri_diacritizer_lexicon_v3.json`.

Combines:
  - Local `hf_perso_arabic_v2/` (v1 + full ks.wiki leads + nawab + injila + fact_cards + IDK + lexicon)
  - PR #54 (`/tmp/pr54_check/data/uqab_11/`) net-new: `bpcc_seed_human`, `bpcc_daily_conv` (phone-stripped),
    `bpcc_wiki`, `strict_r12a_new_only`, `r3_cpt`, `r3_par`, `r5_meta`, `r5_vikas`, `abstention_sft` + `dpo`
    (explicitly DROPS noisy `bpcc_nllb_filtered_silver`!)
  - Round 8 (`data/uqab_11/expansion_round8/`): `DeheemBhat` news, `Aadilgani`, `gaash-lab`, `Tawseef-Mir` WSD,
    `HPLT 2.0`, `FineWeb-2`, `DCAD-2000`, `OPUS/wikimedia`, `OPUS/translatewiki` (template-cleaned),
    `kaikki.org` (Oct 2026), `Omarrran` SFT (keeps `Rutts07/mgap` isolated in `silver_mt`!)
  - `SMUQamar/Kashmiri-English-Parallel-Corpus` (30K aligned `EN <-> KS` pairs from `/tmp/smuqamar_30k/`)

Strictly blocks EXACT + 8-GRAM word overlap against:
  - `FLORES+ dev` (997) & `FLORES+ devtest` (1,012) — both `kas_Arab` AND `eng_Latn`
  - `ud-kashmiri-zaan/evaluation.jsonl`, `opus-en-ks/evaluation-silver.jsonl`,
    `user-reviewed-heldout-grammar.json`, `heldout_probes.jsonl`, `kashmiri_native_bench.jsonl`, `koshur_eval/`
"""

from __future__ import annotations

from collections import Counter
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
from scripts.kashmiri_qa.scorer import (
    QualityConfig,
    VALID_FINAL_GHUNNA_TOKENS,
    assess_kashmiri_text,
    compute_diacritic_density,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
V2_DATA = REPO_ROOT / "data/uqab_11/hf_perso_arabic_v2/data"
PR54_DIR = Path("/tmp/pr54_check/data/uqab_11")
R8_DIR = REPO_ROOT / "data/uqab_11/expansion_round8"
SMU_DIR = Path("/tmp/smuqamar_30k")
FLORES_DIR = Path("/tmp/flores_plus")
V3_DIR = REPO_ROOT / "data/uqab_11/hf_perso_arabic_v3"

SYSTEM_PROMPT = (
    "تُہۍ چھِو اَکھ مٲہِر، قُدرَتی تہٕ صٲف کٲشُر اے آیی مَدَتگار (Uqab Kashmiri Assistant)۔ "
    "صرف صٔحیٖح کٲشُر اِملا، پوٗرٕ حَرکات تہٕ قَواعِد سۭتۍ جَواب دیِو۔ "
    "یۄس کَتھ پَتہ نہٕ آسہِ یا یُس تَصدیٖق نہٕ آسہِ، تَتھ منٛز صٲف ؤنِو زِ مےٚ چھُنہٕ پَتہ۔"
)

DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC_RE = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB_RE = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653]")
ARAB_WORD_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")
LATIN_WORD_RE = re.compile(r"[A-Za-z0-9']+")
PHONE_RE = re.compile(r"\d{8,}")
TEMPLATE_RE = re.compile(r"\{\{[^{}]*\}\}")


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
    return any(
        "\u06ba" in w.strip("،۔؟!.,:«»\"'()[]؛") and w.strip("،۔؟!.,:«»\"'()[]؛") not in VALID_FINAL_GHUNNA_TOKENS
        for w in text.split()
    )


def _clean_ks(raw: str) -> str:
    s = str(raw or "").replace("جموں و کشمیر", "جوٚم تہٕ کٔشیٖر").replace("جموں", "جوٚم")
    return canonicalize_kashmiri(s.strip())["normalized"]


def _is_strict_ks(text: str) -> bool:
    if not text or not ARAB_WORD_RE.search(text):
        return False
    if DEV_SHRD_RE.search(text) or OTHER_INDIC_RE.search(text) or BAD_ARAB_RE.search(text):
        return False
    if _bad_ghunna(text) or PHONE_RE.search(text):
        return False
    return text == unicodedata.normalize("NFC", text)


def _ks_ngrams8(text: str) -> set[str]:
    ws = ARAB_WORD_RE.findall(text)
    if len(ws) < 8:
        return set()
    return {" ".join(ws[i : i + 8]) for i in range(len(ws) - 7)}


def _en_ngrams8(text: str) -> set[str]:
    ws = [w.lower() for w in LATIN_WORD_RE.findall(text)]
    if len(ws) < 8:
        return set()
    return {" ".join(ws[i : i + 8]) for i in range(len(ws) - 7)}


def _load_eval_blocklist() -> tuple[set[str], set[str], set[str], Counter[str]]:
    eval_exact: set[str] = set()
    eval_ks_8g: set[str] = set()
    eval_en_8g: set[str] = set()
    counts: Counter[str] = Counter()

    def _add_ks(s: Any, tag: str) -> None:
        if isinstance(s, str) and ARAB_WORD_RE.search(s):
            eval_exact.add(exact_fingerprint(s))
            eval_ks_8g.update(_ks_ngrams8(s))
            counts[tag] += 1

    def _add_en(s: Any, tag: str) -> None:
        if isinstance(s, str) and len(LATIN_WORD_RE.findall(s)) >= 4:
            eval_exact.add(s.strip().lower())
            eval_en_8g.update(_en_ngrams8(s))
            counts[tag] += 1

    # FLORES+ dev & devtest (kas_Arab + eng_Latn)
    for fn in ("dev_kas_Arab.jsonl", "devtest_kas_Arab.jsonl"):
        for r in _iter_jsonl(FLORES_DIR / fn):
            _add_ks(r.get("text"), f"flores_{fn}")
    for fn in ("dev_eng_Latn.jsonl", "devtest_eng_Latn.jsonl"):
        for r in _iter_jsonl(FLORES_DIR / fn):
            _add_en(r.get("text"), f"flores_{fn}")

    # Local repo eval suites
    for rel in [
        "training-data/ud-kashmiri-zaan/evaluation.jsonl",
        "training-data/opus-en-ks/evaluation-silver.jsonl",
        "data/uqab_11/heldout_probes.jsonl",
        "data/uqab_11/kashmiri_native_bench.jsonl",
        "data/uqab_11/koshur_eval/en_to_ks_ud_zaan.jsonl",
        "data/uqab_11/koshur_eval/en_to_ks_opus_eval.jsonl",
        "data/uqab_11/koshur_eval/grammar_honorifics_culture.jsonl",
    ]:
        for r in _iter_jsonl(REPO_ROOT / rel):
            for k in ("kashmiri", "reference", "prompt"):
                _add_ks(r.get(k), Path(rel).name)
            for k in ("english", "source_text"):
                _add_en(r.get(k), Path(rel).name)

    hg = REPO_ROOT / "training-data/user-reviewed-heldout-grammar.json"
    if hg.exists():
        for rec in json.loads(hg.read_text(encoding="utf-8")).get("records") or []:
            if isinstance(rec, dict):
                _add_ks(rec.get("kashmiri") or rec.get("target"), "heldout_grammar")
                _add_en(rec.get("english") or rec.get("prompt"), "heldout_grammar")

    return eval_exact, eval_ks_8g, eval_en_8g, counts


def _is_eval_leak(ks: str, en: str, eval_exact: set[str], eval_ks_8g: set[str], eval_en_8g: set[str]) -> bool:
    if ks:
        if exact_fingerprint(ks) in eval_exact:
            return True
        if _ks_ngrams8(ks) & eval_ks_8g:
            return True
    if en:
        if en.strip().lower() in eval_exact:
            return True
        if _en_ngrams8(en) & eval_en_8g:
            return True
    return False


def main() -> None:
    eval_exact, eval_ks_8g, eval_en_8g, blk_counts = _load_eval_blocklist()
    print(f"Eval guardrails loaded: exact={len(eval_exact):,}, ks_8g={len(eval_ks_8g):,}, en_8g={len(eval_en_8g):,}, flores_dev={blk_counts['flores_dev_kas_Arab.jsonl']}, flores_devtest={blk_counts['flores_devtest_kas_Arab.jsonl']}", flush=True)

    stats = Counter()
    seen_ks: set[str] = set()
    seen_sft: set[str] = set()
    seen_dpo: set[str] = set()
    seen_fc: set[str] = set()
    seen_lex: set[str] = set()

    sft_gold: list[dict[str, Any]] = []
    sft_silver: list[dict[str, Any]] = []
    parallel_human: list[dict[str, Any]] = []
    silver_mt: list[dict[str, Any]] = []
    news_rows: list[dict[str, Any]] = []
    fact_cards: list[dict[str, Any]] = []
    dpo_rows: list[dict[str, Any]] = []
    cpt_rows: list[dict[str, Any]] = []
    lex_rows: list[dict[str, Any]] = []

    def _add_sft(lst: list[dict[str, Any]], msgs: list[dict[str, str]], src: str, task: str, tier: str) -> None:
        asst = " ".join(m["content"] for m in msgs if m["role"] == "assistant")
        usr = " ".join(m["content"] for m in msgs if m["role"] == "user")
        asst_c = _clean_ks(asst)
        if not _is_strict_ks(asst_c) or DEV_SHRD_RE.search(usr):
            stats[f"drop:{src}:purity"] += 1
            return
        if _is_eval_leak(asst_c, usr, eval_exact, eval_ks_8g, eval_en_8g):
            stats[f"blocked_eval:{src}"] += 1
            return
        key = exact_fingerprint("\n".join(m["role"] + ":" + _clean_ks(m["content"]) if m["role"] == "assistant" else m["role"] + ":" + m["content"] for m in msgs if m["role"] != "system"))
        if key in seen_sft:
            stats[f"dup_sft:{src}"] += 1
            return
        seen_sft.add(key)
        seen_ks.add(exact_fingerprint(asst_c))
        clean_msgs = [
            {"role": m["role"], "content": _clean_ks(m["content"]) if m["role"] == "assistant" or (m["role"] == "system" and ARAB_WORD_RE.search(m["content"])) else m["content"]}
            for m in msgs
        ]
        lst.append({"messages": clean_msgs, "source": src, "task": task, "tier": tier})
        stats[f"kept:{task}"] += 1

    # 1. Local v2 SFT Gold, SFT Silver, DPO, Fact Cards
    for r in _iter_jsonl(V2_DATA / "sft_gold.jsonl"):
        _add_sft(sft_gold, r["messages"], str(r.get("source", "v2_gold")), str(r.get("task", "sft")), "gold")
    for r in _iter_jsonl(V2_DATA / "sft_silver.jsonl"):
        _add_sft(sft_silver, r["messages"], str(r.get("source", "v2_silver")), str(r.get("task", "sft")), "silver")
    # PR #54 Abstention SFT
    for r in _iter_jsonl(PR54_DIR / "uqab_12_abstention/abstention_sft.jsonl"):
        if isinstance(r.get("messages"), list):
            _add_sft(sft_gold, r["messages"], "pr54_abstention", "honesty_idk", "gold")
    # Round 8 Omarrran SFT
    for r in _iter_jsonl(R8_DIR / "round8_sft_new.jsonl"):
        if isinstance(r.get("messages"), list):
            _add_sft(sft_gold, r["messages"], str(r.get("source", "round8_sft")), "sft", "gold")

    # 2. DPO (v2 + PR #54 abstention DPO)
    for p, default_src in [(V2_DATA / "dpo.jsonl", "v2_dpo"), (PR54_DIR / "uqab_12_abstention/abstention_dpo.jsonl", "pr54_abstention_dpo")]:
        for r in _iter_jsonl(p):
            prompt = str(r.get("prompt", "")).strip()
            chosen = _clean_ks(str(r.get("chosen", "")))
            rejected = str(r.get("rejected", "")).strip()
            if not prompt or not _is_strict_ks(chosen) or not rejected or DEV_SHRD_RE.search(prompt):
                continue
            if _is_eval_leak(chosen, prompt, eval_exact, eval_ks_8g, eval_en_8g):
                stats["blocked_eval:dpo"] += 1
                continue
            dk = exact_fingerprint(prompt + "\0" + chosen)
            if dk in seen_dpo:
                continue
            seen_dpo.add(dk)
            dpo_rows.append({"prompt": prompt, "chosen": chosen, "rejected": rejected, "category": str(r.get("category", "quality")), "source": str(r.get("source", default_src))})

    # 3. Fact Cards (v2 561)
    for r in _iter_jsonl(V2_DATA / "fact_cards.jsonl"):
        fk = _clean_ks(r.get("fact_ks", ""))
        if not _is_strict_ks(fk) or _is_eval_leak(fk, r.get("english_context", ""), eval_exact, eval_ks_8g, eval_en_8g):
            stats["blocked_eval:fact_cards"] += 1
            continue
        fp = exact_fingerprint(fk)
        if fp in seen_fc:
            continue
        seen_fc.add(fp)
        r["fact_ks"] = fk
        fact_cards.append(r)

    # 4. High-quality Parallel EN <-> KS (PR #54 BPCC human/daily/wiki + PR #54 r3_par + Round 8 gaash/OPUS/kaikki + SMUQamar 30K)
    # Explicitly DROPS noisy bpcc_nllb_filtered_silver.jsonl!
    def _add_par(en: str, raw_ks: str, src: str, tier: str, dest: list[dict[str, Any]], license_str: str) -> None:
        en_c = re.sub(r"\s+", " ", str(en or "").strip())
        ks = _clean_ks(raw_ks)
        if not en_c or DEV_SHRD_RE.search(en_c) or TEMPLATE_RE.search(en_c) or not _is_strict_ks(ks):
            stats[f"drop_par:{src}"] += 1
            return
        if _is_eval_leak(ks, en_c, eval_exact, eval_ks_8g, eval_en_8g):
            stats[f"blocked_eval_par:{src}"] += 1
            return
        fp = exact_fingerprint(ks)
        if fp in seen_ks:
            stats[f"dup_par:{src}"] += 1
            return
        seen_ks.add(fp)
        d = compute_diacritic_density(ks)
        dest.append({
            "english": en_c,
            "kashmiri": ks,
            "word_count": d["arabic_words"],
            "marks_per_word": d["marks_per_word"],
            "tier": tier,
            "source": src,
            "license": license_str,
        })

    for rel, src, tier, lic in [
        ("expansion_round7_bpcc/bpcc_seed_human_en_ks.jsonl", "ai4bharat/BPCC-seed-human", "human", "CC0/AI4Bharat"),
        ("expansion_round7_bpcc/bpcc_wiki_en_ks.jsonl", "ai4bharat/BPCC-wiki", "human", "CC-BY-SA/AI4Bharat"),
        ("expansion_round7_bpcc/bpcc_daily_conv_en_ks.jsonl", "ai4bharat/BPCC-daily", "human", "CC0/AI4Bharat"),
        ("expansion_round3/parallel_new_en_ks.jsonl", "pr54_r3_parallel", "silver", "open"),
    ]:
        for r in _iter_jsonl(PR54_DIR / rel):
            en = r.get("english") or r.get("en") or r.get("src") or ""
            ks = r.get("kashmiri") or r.get("ks") or r.get("target") or r.get("text") or ""
            _add_par(str(en), str(ks), src, tier, parallel_human, lic)

    # Round 8 parallel (route Rutts07/mgap into silver_mt!)
    for r in _iter_jsonl(R8_DIR / "round8_parallel_en_ks_new.jsonl"):
        src = str(r.get("source", "round8_par"))
        dest = silver_mt if "mgap" in src else parallel_human
        tier = "silver_mt" if "mgap" in src else str(r.get("tier", "silver"))
        _add_par(str(r.get("english", "")), str(r.get("kashmiri", "")), src, tier, dest, str(r.get("license", "open")))

    # Newly unlocked SMUQamar 30K aligned EN <-> KS (exact 1-line glue fix at index 19999:
    # EN[19999] + EN[20000] "GULALA SHAH" merged into KS[19999]; route to silver_mt due to MT quality)
    smu_en = SMU_DIR / "English.txt"
    smu_ks = SMU_DIR / "Kashmiri.txt"
    if smu_en.exists() and smu_ks.exists():
        en_lines = smu_en.read_text(encoding="utf-8", errors="replace").splitlines()
        ks_lines = smu_ks.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(en_lines) == 30000 and len(ks_lines) == 29999 and "GULALA SHAH" in en_lines[20000]:
            aligned_smu = list(zip(en_lines[:19999], ks_lines[:19999])) + list(zip(en_lines[20001:], ks_lines[20000:]))
        else:
            aligned_smu = list(zip(en_lines, ks_lines)) if len(en_lines) == len(ks_lines) else []
        for en, ks in aligned_smu:
            _add_par(en, ks, "SMUQamar/Kashmiri-English-Parallel-Corpus-30K", "silver_mt", silver_mt, "HF-gated-approved")

    # 5. News (DeheemBhat 10-domain manually refined Kashmiri news snippets!)
    for r in _iter_jsonl(R8_DIR / "round8_news_ks_arab.jsonl"):
        ks = _clean_ks(r.get("text", ""))
        if not _is_strict_ks(ks):
            continue
        if _is_eval_leak(ks, "", eval_exact, eval_ks_8g, eval_en_8g):
            stats["blocked_eval:news"] += 1
            continue
        fp = exact_fingerprint(ks)
        if fp in seen_ks:
            continue
        seen_ks.add(fp)
        d = compute_diacritic_density(ks)
        news_rows.append({
            "text": ks,
            "category": str(r.get("category", "news")),
            "word_count": d["arabic_words"],
            "marks_per_word": d["marks_per_word"],
            "source": "DeheemBhat/Kashmiri-News-Snippets",
            "license": "GitHub-research",
        })

    # 6. CPT Monolingual Prose (local v2 + PR #54 kswiki/r3/r5 + Round 8 cpt)
    def _add_cpt(raw_t: str, src: str, tier: str) -> None:
        t = _clean_ks(raw_t)
        if not _is_strict_ks(t):
            stats[f"drop_cpt:{src}"] += 1
            return
        if _is_eval_leak(t, "", eval_exact, eval_ks_8g, eval_en_8g):
            stats[f"blocked_eval_cpt:{src}"] += 1
            return
        fp = exact_fingerprint(t)
        if fp in seen_ks:
            stats[f"dup_cpt:{src}"] += 1
            return
        seen_ks.add(fp)
        d = compute_diacritic_density(t)
        cpt_rows.append({"text": t, "word_count": d["arabic_words"], "marks_per_word": d["marks_per_word"], "tier": tier, "source": src})

    for r in _iter_jsonl(V2_DATA / "cpt.jsonl"):
        _add_cpt(str(r.get("text", "")), str(r.get("source", "v2_cpt")), str(r.get("tier", "silver")))
    for rel, src in [
        ("expansion_round3/ks_wikipedia_complete/strict_r12a_new_only.jsonl", "ks.wikipedia.org-full"),
        ("expansion_round3/cpt_new_ks_arab.jsonl", "pr54_r3_cpt"),
        ("expansion_round5/meta_wikimedia_ks_arab.jsonl", "meta.wikimedia.org"),
        ("expansion_round5/vikaspedia_ks_arab_cached.jsonl", "vikaspedia_cached"),
    ]:
        for r in _iter_jsonl(PR54_DIR / rel):
            txt = r.get("text") or r.get("content") or r.get("kashmiri") or ""
            _add_cpt(str(txt), src, str(r.get("tier", "silver")))
    for r in _iter_jsonl(R8_DIR / "round8_cpt_new.jsonl"):
        _add_cpt(str(r.get("text", "")), str(r.get("source", "round8_cpt")), str(r.get("tier", "silver")))

    # 7. Lexicon (v2 + Round 8 kaikki)
    for p in (V2_DATA / "lexicon.jsonl", R8_DIR / "round8_lexicon_new.jsonl"):
        for r in _iter_jsonl(p):
            kc = _clean_ks(str(r.get("kashmiri", "")))
            if not _is_strict_ks(kc):
                continue
            de = str(r.get("definition_en", "")).strip()
            if DEV_SHRD_RE.search(de):
                continue
            dk = _clean_ks(str(r.get("definition_ks", ""))) if r.get("definition_ks") else ""
            if dk and not _is_strict_ks(dk):
                dk = ""
            fp = exact_fingerprint(kc) + "\0" + (de.lower() or exact_fingerprint(dk))
            if fp in seen_lex:
                continue
            seen_lex.add(fp)
            lex_rows.append({
                "kashmiri": kc,
                "definition_en": de,
                "definition_ks": dk,
                "pos": str(r.get("pos", "")),
                "gender": str(r.get("gender", "")),
                "is_proverb": bool(r.get("is_proverb")),
                "marks_per_word": compute_diacritic_density(kc)["marks_per_word"],
                "source": str(r.get("source", p.stem)),
            })

    # Write all v3 splits
    data_out = V3_DIR / "data"
    data_out.mkdir(parents=True, exist_ok=True)
    splits = [
        ("sft_gold", sft_gold, lambda r: " ".join(m["content"] for m in r["messages"] if m["role"] == "assistant")),
        ("sft_silver", sft_silver, lambda r: " ".join(m["content"] for m in r["messages"] if m["role"] == "assistant")),
        ("parallel_en_ks", parallel_human, lambda r: r["kashmiri"]),
        ("silver_mt_en_ks", silver_mt, lambda r: r["kashmiri"]),
        ("news_ks_arab", news_rows, lambda r: r["text"]),
        ("fact_cards", fact_cards, lambda r: r["fact_ks"]),
        ("dpo", dpo_rows, lambda r: r["chosen"]),
        ("cpt", cpt_rows, lambda r: r["text"]),
        ("lexicon", lex_rows, lambda r: r["kashmiri"]),
    ]

    audit: dict[str, Any] = {}
    for name, rows, ks_fn in splits:
        _write_jsonl(data_out / f"{name}.jsonl", rows)
        dev = indic = bad = gh = nfc = ph = words = marks = 0
        for r in rows:
            kt = ks_fn(r)
            if DEV_SHRD_RE.search(kt): dev += 1
            if OTHER_INDIC_RE.search(kt): indic += 1
            if BAD_ARAB_RE.search(kt): bad += 1
            if _bad_ghunna(kt): gh += 1
            if kt != unicodedata.normalize("NFC", kt): nfc += 1
            if PHONE_RE.search(kt): ph += 1
            d = compute_diacritic_density(kt)
            words += d["arabic_words"]
            marks += d["diacritic_marks"]
        audit[name] = {
            "rows": len(rows),
            "kashmiri_words": words,
            "avg_marks_per_word": round(marks / words, 4) if words else 0.0,
            "dev_or_shrd": dev, "other_indic": indic, "bad_arab": bad, "bad_ghunna": gh, "non_nfc": nfc, "phone8+": ph,
        }
        for k in ("dev_or_shrd", "other_indic", "bad_arab", "bad_ghunna", "non_nfc", "phone8+"):
            if audit[name][k] != 0:
                raise RuntimeError(f"V3 PURITY FAIL in {name}: {k}={audit[name][k]}")

    total_rows = sum(v["rows"] for v in audit.values())
    total_words = sum(v["kashmiri_words"] for v in audit.values())

    # Write HF Dataset Card
    cfg_yaml = "\n".join(f"- config_name: {n}\n  data_files:\n  - split: train\n    path: data/{n}.jsonl" for n, _, _ in splits)
    table_rows = "\n".join(f"| `{n}` | {audit[n]['rows']:,} | {audit[n]['kashmiri_words']:,} | {audit[n]['avg_marks_per_word']:.3f} |" for n, _, _ in splits)
    readme = f"""---
language:
- ks
language_bcp47:
- ks-Arab
license:
- cc-by-sa-4.0
pretty_name: Uqab 1.2 v3 Kashmiri (Perso-Arabic Only, FLORES+-Decontaminated)
size_categories:
- 100K<n<1M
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
- news
- fact-cards
- low-resource
configs:
{cfg_yaml}
---

# Uqab 1.2 v3 Kashmiri Dataset (`ks-Arab` Only, FLORES+-Decontaminated)

Unified, strictly **Perso-Arabic Kashmiri (`ks-Arab`, r12a v32)** corpus combining `Uqab 1.1` + local `v2` + **PR #54** (`BPCC` human/daily/wiki, full `ks.wikipedia.org`, `Rasa`/`oldi`/`IndicCorpV2`/`smol`/`meta`/`vikas`, abstention) + **Round 8** (`DeheemBhat` 10-domain refined news snippets, `Aadilgani`, `gaash-lab`, `Tawseef-Mir` WSD, `HPLT 2.0`, `FineWeb-2`, `DCAD-2000`, `OPUS/wikimedia`, `OPUS/translatewiki`, `kaikki.org`) + **`SMUQamar 30K` aligned `EN ↔ KS`**.

- **Dropped intentionally**: noisy `bpcc_nllb_filtered_silver.jsonl`, `479` phone/ID rows in `bpcc_daily_conv`, `ai4bharat/sangraha` KrutiDev mojibake, `humairmunirawn/xp3x-kashmiri` (`FLORES+ devtest` contamination).
- **Decontaminated (exact + 8-gram word overlap)** against **`FLORES+ dev` (997)**, **`FLORES+ devtest` (1,012)**, `ud-kashmiri-zaan`, `opus-eval`, `user-reviewed-heldout-grammar`, `heldout_probes`, `kashmiri_native_bench`, and `koshur_eval/`.
- **Totals:** **{total_rows:,} unique rows / {total_words:,} Kashmiri words** — verified **0** Devanagari, **0** Sharada, **0** other Indic, **0** r12a-forbidden, **0** non-KS Arabic/Urdu, **0** bad `ں`, **0** non-NFC, **0** `8+`-digit phone IDs.

| Config | Rows | Kashmiri Words | Avg Marks/Word |
| --- | ---: | ---: | ---: |
{table_rows}
"""
    (V3_DIR / "README.md").write_text(readme, encoding="utf-8")

    # Retrain Diacritizer v3 on the FULL v3 clean corpus (strictly excluding FLORES+, ud-zaan, opus-eval!)
    diac_v3 = KashmiriDiacritizer()
    diac_v3.load_default_repo_corpora()
    diac_v3.train_on_texts([r["fact_ks"] for r in fact_cards], weight=4)
    diac_v3.train_on_texts([r["kashmiri"] for r in lex_rows], weight=3)
    diac_v3.train_on_texts([r["kashmiri"] for r in parallel_human if r["tier"] == "human"], weight=3)
    diac_v3.train_on_texts([r["kashmiri"] for r in parallel_human if r["tier"] != "human"], weight=1)
    diac_v3.train_on_texts([r["text"] for r in news_rows], weight=2)
    diac_v3.train_on_texts([r["text"] for r in cpt_rows if r["tier"] == "gold"], weight=2)
    diac_v3.train_on_texts([r["text"] for r in cpt_rows if r["tier"] != "gold"], weight=1)
    v3_model = REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v3.json"
    diac_v3.save(v3_model)

    # Honest comparison: v2 vs v3 on unseen ud-zaan (179 pure) + FLORES+ dev (997) + FLORES+ devtest (1,012)
    zaan_pure = [
        r["kashmiri"] for r in _iter_jsonl(REPO_ROOT / "training-data/ud-kashmiri-zaan/evaluation.jsonl") if not DEV_SHRD_RE.search(r["kashmiri"])
    ]
    flores_dev = [r["text"] for r in _iter_jsonl(FLORES_DIR / "dev_kas_Arab.jsonl")]
    flores_devtest = [r["text"] for r in _iter_jsonl(FLORES_DIR / "devtest_kas_Arab.jsonl")]
    diac_v2 = KashmiriDiacritizer.load(REPO_ROOT / "data/uqab_11/kashmiri_diacritizer_lexicon_v2.json")

    eval_cmp = {
        "v2_ud_zaan_179": evaluate_diacritizer(diac_v2, zaan_pure),
        "v3_ud_zaan_179": evaluate_diacritizer(diac_v3, zaan_pure),
        "v2_flores_dev_997": evaluate_diacritizer(diac_v2, flores_dev),
        "v3_flores_dev_997": evaluate_diacritizer(diac_v3, flores_dev),
        "v2_flores_devtest_1012": evaluate_diacritizer(diac_v2, flores_devtest),
        "v3_flores_devtest_1012": evaluate_diacritizer(diac_v3, flores_devtest),
    }

    eval_blocks = {k: v for k, v in stats.items() if "blocked_eval" in k}
    manifest = {
        "version": "1.2-v3",
        "script": "ks-Arab (strictly Perso-Arabic Kashmiri; FLORES+-decontaminated)",
        "total_rows": total_rows,
        "total_kashmiri_words": total_words,
        "eval_blocks_triggered": eval_blocks,
        "total_eval_blocks": sum(eval_blocks.values()),
        "audit": audit,
        "diacritizer_v3_stats": {
            "unique_bases": len(diac_v3.unigrams),
            "bigrams": len(diac_v3.bigrams),
            "model_bytes": v3_model.stat().st_size,
        },
        "diacritizer_comparison": eval_cmp,
    }
    (V3_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
