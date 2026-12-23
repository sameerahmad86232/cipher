#!/usr/bin/env python3
"""Round 8 exhaustive open-web Kashmiri (ks-Arab) harvester.

Processes ALL newly discovered ungated Round 8 sources downloaded to `/tmp/round8_*`:
  - HF Parquets/JSONs: `Aadilgani/kashmiri-text-dataset`, `HPLT/HPLT2.0_cleaned` (kas_Arab),
    `HuggingFaceFW/fineweb-2` (kas_Arab), `openbmb/DCAD-2000` (kas_Arab), `Rutts07/mgap-kas_Arab`,
    `ai4bharat/sangraha` (verified/kas — filters out KrutiDev mojibake), `Omarrran/Sample_kashmiri_sft_dataset`,
    `Maitreyajayaraj/*` (10 clinical/medical/math Kashmiri reasoning batches)
  - GitHub corpora: `gaash-lab/Kashmiri_language_Translation` (CSV + XLSX),
    `DeheemBhat/Multiclass-Classification-of-Kashmiri-News-Snippets` (XLSX),
    `Tawseef-Mir/Kmri_WSD_Dataset` (86 PoS-tagged Kashmiri .txt files, skipping mojibake TSV),
    `izan-majeed/kaeshir-dictionary-data` (JSON lexical DB)
  - Kaikki Wiktionary (`kaikki.org-dictionary-Kashmiri.jsonl`, Oct 2026)
  - OPUS (`wikimedia v20260327`, `translatewiki v2026-07-01`, `GNOME v1`)

Strictly enforces:
  - r12a v32 Unicode canonicalization (`canonicalize_kashmiri`)
  - 0 Devanagari, 0 Sharada, 0 other Indic, 0 r12a-forbidden, 0 non-KS Arabic/Urdu,
    0 bad `ں`, 0 non-NFC, 0 8+-digit phone/ID numbers
  - Exact + 8-gram eval leakage blocking against all local eval suites
  - Deduplication against BOTH local `hf_perso_arabic_v2/` AND PR #54 (`/tmp/pr54_check/data/uqab_11/`)
"""

from __future__ import annotations

from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import pyarrow.parquet as pq

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, exact_fingerprint
from scripts.kashmiri_qa.scorer import (
    Deduplicator,
    QualityConfig,
    VALID_FINAL_GHUNNA_TOKENS,
    assess_kashmiri_text,
    compute_diacritic_density,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "data/uqab_11/expansion_round8"
RAW_GH = Path("/tmp/round8_raw")
RAW_HF = Path("/tmp/round8_hf")
RAW_OPUS = Path("/tmp/round8_opus")
PR54_DIR = Path("/tmp/pr54_check/data/uqab_11")

DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC_RE = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB_RE = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653]")
ARAB_WORD_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")
PHONE_RE = re.compile(r"\d{8,}")


def _bad_ghunna(text: str) -> bool:
    if "\u06ba" not in text:
        return False
    return any(
        "\u06ba" in w.strip("،۔؟!.,:«»\"'()[]؛") and w.strip("،۔؟!.,:«»\"'()[]؛") not in VALID_FINAL_GHUNNA_TOKENS
        for w in text.split()
    )


def _clean_ks(raw: str) -> str:
    s = str(raw or "").replace("جموں و کشمیر", "جوٚم تہٕ کٔشیٖر").replace("جموں", "جوٚم")
    # Strip isolated Devanagari nav header token commonly present in gotquestions.org FineWeb-2 pages
    s = re.sub(r"(?m)^\s*कॉशुर\s*$", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return canonicalize_kashmiri(s)["normalized"]


def _is_strict_ks(text: str) -> bool:
    if not text or not ARAB_WORD_RE.search(text):
        return False
    if DEV_SHRD_RE.search(text) or OTHER_INDIC_RE.search(text) or BAD_ARAB_RE.search(text):
        return False
    if _bad_ghunna(text) or PHONE_RE.search(text):
        return False
    return text == unicodedata.normalize("NFC", text)


def _ngrams8(text: str) -> set[str]:
    ws = ARAB_WORD_RE.findall(text)
    if len(ws) < 8:
        return set()
    return {" ".join(ws[i : i + 8]) for i in range(len(ws) - 7)}


def _read_xlsx_rows(path: Path) -> list[list[str]]:
    """Zero-dependency .xlsx reader using stdlib zipfile + xml.etree."""
    rows_out: list[list[str]] = []
    ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path, "r") as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("a:si", ns):
                shared.append("".join(t.text or "" for t in si.findall(".//a:t", ns)))
        sheet_names = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheet_names:
            return []
        sroot = ET.fromstring(z.read(sheet_names[0]))
        for row_el in sroot.findall(".//a:sheetData/a:row", ns):
            vals: list[str] = []
            for c_el in row_el.findall("a:c", ns):
                ctype = c_el.attrib.get("t", "")
                if ctype == "inlineStr":
                    vals.append("".join(t.text or "" for t in c_el.findall(".//a:t", ns)))
                else:
                    v_el = c_el.find("a:v", ns)
                    if v_el is None or v_el.text is None:
                        vals.append("")
                    elif ctype == "s":
                        idx = int(v_el.text)
                        vals.append(shared[idx] if 0 <= idx < len(shared) else "")
                    else:
                        vals.append(v_el.text)
            if any(v.strip() for v in vals):
                rows_out.append(vals)
    return rows_out


def _get_ks_field(obj: dict[str, Any]) -> str:
    for k in ("kashmiri", "ks", "target", "text", "fact_ks", "answer_ks", "chosen", "content"):
        v = obj.get(k)
        if isinstance(v, str) and ARAB_WORD_RE.search(v):
            return v
    if isinstance(obj.get("messages"), list):
        return " ".join(m.get("content", "") for m in obj["messages"] if m.get("role") == "assistant")
    return ""


def _load_existing_and_eval() -> tuple[set[str], set[str], set[str], set[str]]:
    eval_exact: set[str] = set()
    eval_8g: set[str] = set()
    existing_prose: set[str] = set()
    existing_lex: set[str] = set()

    for rel in [
        "training-data/ud-kashmiri-zaan/evaluation.jsonl",
        "training-data/opus-en-ks/evaluation-silver.jsonl",
        "data/uqab_11/heldout_probes.jsonl",
        "data/uqab_11/kashmiri_native_bench.jsonl",
        "data/uqab_11/koshur_eval/en_to_ks_ud_zaan.jsonl",
        "data/uqab_11/koshur_eval/en_to_ks_opus_eval.jsonl",
        "data/uqab_11/koshur_eval/grammar_honorifics_culture.jsonl",
    ]:
        p = REPO_ROOT / rel
        if not p.exists():
            continue
        for ln in p.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            o = json.loads(ln)
            for k in ("kashmiri", "reference", "prompt"):
                v = o.get(k)
                if isinstance(v, str) and ARAB_WORD_RE.search(v):
                    eval_exact.add(exact_fingerprint(v))
                    eval_8g.update(_ngrams8(v))

    for sp in ("sft_gold", "sft_silver", "cpt", "fact_cards"):
        p = REPO_ROOT / f"data/uqab_11/hf_perso_arabic_v2/data/{sp}.jsonl"
        if not p.exists():
            continue
        for ln in p.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            kt = _get_ks_field(json.loads(ln))
            if kt:
                existing_prose.add(exact_fingerprint(kt))

    for lp in [REPO_ROOT / "data/uqab_11/hf_perso_arabic_v2/data/lexicon.jsonl"]:
        if lp.exists():
            for ln in lp.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    existing_lex.add(exact_fingerprint(json.loads(ln).get("kashmiri", "")))

    if PR54_DIR.exists():
        for rel in [
            "expansion_round7_bpcc/bpcc_seed_human_en_ks.jsonl",
            "expansion_round7_bpcc/bpcc_daily_conv_en_ks.jsonl",
            "expansion_round7_bpcc/bpcc_wiki_en_ks.jsonl",
            "expansion_round7_bpcc/bpcc_nllb_filtered_silver.jsonl",
            "expansion_round3/ks_wikipedia_complete/strict_r12a_new_only.jsonl",
            "expansion_round3/cpt_new_ks_arab.jsonl",
            "expansion_round3/parallel_new_en_ks.jsonl",
            "expansion_round5/meta_wikimedia_ks_arab.jsonl",
            "expansion_round5/vikaspedia_ks_arab_cached.jsonl",
            "uqab_12_abstention/abstention_sft.jsonl",
        ]:
            p = PR54_DIR / rel
            if not p.exists():
                continue
            for ln in p.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                kt = _get_ks_field(json.loads(ln))
                if kt:
                    existing_prose.add(exact_fingerprint(kt))

    return eval_exact, eval_8g, existing_prose, existing_lex


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    eval_exact, eval_8g, existing_prose, existing_lex = _load_existing_and_eval()
    print(f"Guardrails: eval_exact={len(eval_exact):,}, eval_8g={len(eval_8g):,}, existing_prose(v2+PR54)={len(existing_prose):,}, existing_lex={len(existing_lex):,}", flush=True)

    stats: dict[str, Counter[str]] = {}
    def _st(src: str) -> Counter[str]:
        return stats.setdefault(src, Counter())

    cpt_out: list[dict[str, Any]] = []
    par_out: list[dict[str, Any]] = []
    news_out: list[dict[str, Any]] = []
    sft_out: list[dict[str, Any]] = []
    lex_out: list[dict[str, Any]] = []

    seen_prose = set(existing_prose)
    seen_lex = set(existing_lex)
    cfg_cpt = QualityConfig(min_words=4, max_words=1500, min_arabic_share=0.72, gold_marks_per_word=0.75, silver_marks_per_word=0.35, cpt_marks_per_word=0.20)
    cfg_par = QualityConfig(min_words=2, max_words=350, min_arabic_share=0.70, gold_marks_per_word=0.75, silver_marks_per_word=0.35, cpt_marks_per_word=0.20)

    def _try_prose(src: str, raw_ks: str, target_list: list[dict[str, Any]], extra: dict[str, Any] | None = None, license_str: str = "open") -> bool:
        c = _st(src)
        c["raw"] += 1
        ks = _clean_ks(raw_ks)
        if not _is_strict_ks(ks):
            c["rej_purity_or_phone"] += 1
            return False
        fp = exact_fingerprint(ks)
        if fp in eval_exact or (_ngrams8(ks) & eval_8g):
            c["rej_eval_leak"] += 1
            return False
        if fp in seen_prose:
            c["rej_dup_v2_pr54"] += 1
            return False
        qa = assess_kashmiri_text(ks, config=cfg_cpt)
        if not qa.passed:
            c[f"rej_{qa.reasons[0] if qa.reasons else 'qa'}"] += 1
            return False
        seen_prose.add(fp)
        rec = {
            "text": qa.normalized,
            "word_count": len(qa.normalized.split()),
            "marks_per_word": qa.metrics.get("marks_per_word", 0.0),
            "tier": qa.tier,
            "source": src,
            "license": license_str,
        }
        if extra:
            rec.update(extra)
        target_list.append(rec)
        c["kept"] += 1
        c["words"] += rec["word_count"]
        return True

    def _try_par(src: str, en: str, raw_ks: str, license_str: str = "open") -> bool:
        c = _st(src)
        c["raw"] += 1
        en_c = re.sub(r"\s+", " ", str(en or "").strip())
        ks = _clean_ks(raw_ks)
        if not en_c or DEV_SHRD_RE.search(en_c) or not _is_strict_ks(ks):
            c["rej_purity_or_empty"] += 1
            return False
        fp = exact_fingerprint(ks)
        if fp in eval_exact or (_ngrams8(ks) & eval_8g):
            c["rej_eval_leak"] += 1
            return False
        if fp in seen_prose:
            c["rej_dup_v2_pr54"] += 1
            return False
        qa = assess_kashmiri_text(ks, config=cfg_par)
        if not qa.passed:
            c[f"rej_{qa.reasons[0] if qa.reasons else 'qa'}"] += 1
            return False
        seen_prose.add(fp)
        wc = len(qa.normalized.split())
        par_out.append({
            "english": en_c,
            "kashmiri": qa.normalized,
            "word_count": wc,
            "marks_per_word": qa.metrics.get("marks_per_word", 0.0),
            "tier": qa.tier,
            "source": src,
            "license": license_str,
        })
        c["kept"] += 1
        c["words"] += wc
        return True

    def _try_lex(src: str, raw_ks: str, def_en: str, pos: str = "", license_str: str = "open") -> bool:
        c = _st(src)
        c["raw"] += 1
        ks = _clean_ks(raw_ks)
        de = re.sub(r"\s+", " ", str(def_en or "").strip())
        if not de or DEV_SHRD_RE.search(de) or not _is_strict_ks(ks):
            c["rej_purity_or_empty"] += 1
            return False
        if len(ks.split()) > 10:
            c["rej_too_long"] += 1
            return False
        d = compute_diacritic_density(ks)
        if d["marks_per_word"] < 0.45:
            c["rej_low_diac"] += 1
            return False
        fp = exact_fingerprint(ks)
        if fp in seen_lex or fp in eval_exact:
            c["rej_dup"] += 1
            return False
        seen_lex.add(fp)
        lex_out.append({
            "kashmiri": ks,
            "definition_en": de,
            "pos": pos.strip(),
            "marks_per_word": d["marks_per_word"],
            "source": src,
            "license": license_str,
        })
        c["kept"] += 1
        c["words"] += d["arabic_words"]
        return True

    # --- 1. Aadilgani/kashmiri-text-dataset (29,999 rows) ---
    t = pq.read_table(RAW_HF / "aadilgani_v1.parquet")
    for val in t["kashmiri_text"].to_pylist():
        _try_prose("Aadilgani/kashmiri-text-dataset", val, cpt_out, license_str="HF-public")

    # --- 2. HPLT 2.0 cleaned (kas_Arab) ---
    t = pq.read_table(RAW_HF / "hplt2_train.parquet")
    for doc, url in zip(t["text"].to_pylist(), t["u"].to_pylist()):
        for para in str(doc or "").splitlines():
            if len(para.split()) >= 5:
                _try_prose("HPLT/HPLT2.0_cleaned (kas_Arab)", para, cpt_out, extra={"url": str(url or "")}, license_str="CC0/HPLT")

    # --- 3. FineWeb-2 (kas_Arab) + DCAD-2000 (kas_Arab) ---
    for fn, src_lbl in [
        ("dcad_fineweb2_keep.jsonl", "openbmb/DCAD-2000 (kas_Arab)"),
    ]:
        for ln in (RAW_HF / fn).read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            doc = json.loads(ln).get("text", "")
            for para in str(doc).splitlines():
                if len(para.split()) >= 5:
                    _try_prose(src_lbl, para, cpt_out, license_str="ODC-By/DCAD")
    for fn in ("fineweb2_train.parquet", "fineweb2_test.parquet"):
        t = pq.read_table(RAW_HF / fn)
        for doc, url in zip(t["text"].to_pylist(), t["url"].to_pylist()):
            for para in str(doc or "").splitlines():
                if len(para.split()) >= 5:
                    _try_prose("HuggingFaceFW/fineweb-2 (kas_Arab)", para, cpt_out, extra={"url": str(url or "")}, license_str="ODC-By")

    # --- 4. ai4bharat/sangraha (verified/kas — filters out KrutiDev mojibake!) ---
    t = pq.read_table(RAW_HF / "sangraha_kas.parquet")
    for doc in t["text"].to_pylist():
        for para in str(doc or "").splitlines():
            if len(para.split()) >= 5:
                _try_prose("ai4bharat/sangraha (kas)", para, cpt_out, license_str="CC-0/AI4Bharat")

    # --- 5. Rutts07/mgap-kas_Arab (2,000 parallel narrative paragraphs!) ---
    t = pq.read_table(RAW_HF / "mgap_train.parquet")
    for en, ks in zip(t["Text"].to_pylist(), t["Translated_Text"].to_pylist()):
        _try_par("Rutts07/mgap-kas_Arab", en, ks, license_str="HF-public")

    # --- 6. Omarrran & Maitreyajayaraj SFT JSONs ---
    for ln in (RAW_HF / "omar_sample_sft.jsonl").read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln.strip():
            continue
        obj = json.loads(ln)
        msgs = obj.get("messages") or []
        asst = " ".join(m.get("content", "") for m in msgs if m.get("role") == "assistant")
        if _try_prose("Omarrran/Sample_kashmiri_sft_dataset", asst, [], license_str="HF-public"):
            sft_out.append({"messages": msgs, "source": "Omarrran/Sample_kashmiri_sft_dataset"})
    for mp in sorted(RAW_HF.glob("maitreya_*.json")):
        try:
            arr = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(arr, list):
            continue
        for obj in arr:
            msgs = obj.get("messages") or []
            if not msgs:
                continue
            asst = " ".join(m.get("content", "") for m in msgs if m.get("role") == "assistant")
            c = _st("Maitreyajayaraj/clinical_math_reasoning")
            c["raw"] += 1
            ks_c = _clean_ks(asst)
            if _is_strict_ks(ks_c) and exact_fingerprint(ks_c) not in seen_prose and exact_fingerprint(ks_c) not in eval_exact:
                qa = assess_kashmiri_text(ks_c, cfg_par)
                if qa.passed:
                    seen_prose.add(exact_fingerprint(ks_c))
                    sft_out.append({"messages": msgs, "source": f"Maitreyajayaraj/{mp.stem}"})
                    c["kept"] += 1
                    c["words"] += len(ARAB_WORD_RE.findall(ks_c))
                else:
                    c[f"rej_{qa.reasons[0] if qa.reasons else 'qa'}"] += 1
            else:
                c["rej_purity_or_dup"] += 1

    # --- 7. gaash-lab/Kashmiri_language_Translation (CSV + XLSX) ---
    gl_dir = RAW_GH / "gaash_lab"
    for csv_p in [gl_dir / "dataset.csv", gl_dir / "dataset1.csv"]:
        if not csv_p.exists():
            continue
        with csv_p.open(encoding="utf-8", errors="replace") as f:
            reader = csv.reader(f)
            header = next(reader, [])
            for row in reader:
                if len(row) < 2:
                    continue
                # Auto-detect which column has Arabic-script Kashmiri
                en_col = ks_col = ""
                for cell in row:
                    if ARAB_WORD_RE.search(cell) and not ks_col:
                        ks_col = cell
                    elif re.search(r"[A-Za-z]{3,}", cell) and not DEV_SHRD_RE.search(cell) and not en_col:
                        en_col = cell
                if en_col and ks_col:
                    _try_par("gaash-lab/Kashmiri_language_Translation", en_col, ks_col, license_str="GitHub-open")
    for xp in [gl_dir / "Final_Combined_Corpora.xlsx"]:
        if xp.exists():
            for row in _read_xlsx_rows(xp)[1:]:
                en_col = ks_col = ""
                for cell in row:
                    if ARAB_WORD_RE.search(cell) and not ks_col:
                        ks_col = cell
                    elif re.search(r"[A-Za-z]{3,}", cell) and not DEV_SHRD_RE.search(cell) and not en_col:
                        en_col = cell
                if en_col and ks_col:
                    _try_par("gaash-lab/Kashmiri_language_Translation", en_col, ks_col, license_str="GitHub-open")

    # --- 8. DeheemBhat Kashmiri News Snippets (XLSX) ---
    news_xp = RAW_GH / "news_snippets/Kashmiri News Snippet Dataset.xlsx"
    if news_xp.exists():
        rows = _read_xlsx_rows(news_xp)
        for row in rows[1:]:
            if not row:
                continue
            ks_cell = next((c for c in row if ARAB_WORD_RE.search(c)), "")
            cat_cell = next((c for c in row if c != ks_cell and c.strip() and not ARAB_WORD_RE.search(c)), "news")
            if ks_cell:
                _try_prose("DeheemBhat/Kashmiri-News-Snippets", ks_cell, news_out, extra={"category": cat_cell.strip()}, license_str="GitHub-research")

    # --- 9. Tawseef-Mir/Kmri_WSD_Dataset (86 PoS-tagged .txt files, skipping mojibake Kashmiri_English.txt!) ---
    for tp in sorted((RAW_GH / "wsd").glob("*.txt")):
        if tp.name == "Kashmiri_English.txt":
            continue
        lines = tp.read_text(encoding="utf-8", errors="replace").splitlines()
        tokens: list[str] = []
        for ln in lines:
            parts = ln.strip().split("\t")
            tok = parts[0].strip() if parts else ""
            if not tok:
                if len(tokens) >= 4:
                    _try_prose("Tawseef-Mir/Kmri_WSD_Dataset", " ".join(tokens), cpt_out, extra={"wsd_target": tp.stem}, license_str="GitHub-research")
                tokens = []
                continue
            tokens.append(tok)
            if tok.endswith(("۔", "؟", "!", ".")):
                if len(tokens) >= 4:
                    _try_prose("Tawseef-Mir/Kmri_WSD_Dataset", " ".join(tokens), cpt_out, extra={"wsd_target": tp.stem}, license_str="GitHub-research")
                tokens = []
        if len(tokens) >= 4:
            _try_prose("Tawseef-Mir/Kmri_WSD_Dataset", " ".join(tokens), cpt_out, extra={"wsd_target": tp.stem}, license_str="GitHub-research")

    # --- 10. izan-majeed/kaeshir-dictionary-data ---
    for jp in ["dictionary-words.json", "collected-words.json"]:
        p = RAW_GH / "kaeshir_dict/kashmiri/data" / jp
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        items = data if isinstance(data, list) else data.get("words", data.get("data", list(data.values()) if isinstance(data, dict) else []))
        for it in items:
            if not isinstance(it, dict):
                continue
            ks = str(it.get("kashmiri") or it.get("ks") or it.get("word") or it.get("term") or it.get("k") or "")
            en = str(it.get("english") or it.get("en") or it.get("meaning") or it.get("definition") or it.get("e") or "")
            pos = str(it.get("pos") or it.get("part_of_speech") or "")
            if ks and en:
                _try_lex("izan-majeed/kaeshir-dictionary-data", ks, en, pos=pos, license_str="MIT/Open")

    # --- 11. Kaikki.org Wiktionary Kashmiri JSONL (Oct 2026 — examples + inflections + senses!) ---
    kk_p = RAW_GH / "kaikki_ks.jsonl"
    if kk_p.exists():
        for ln in kk_p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            o = json.loads(ln)
            word = str(o.get("word", ""))
            pos = str(o.get("pos", ""))
            for s in o.get("senses") or []:
                glosses = "; ".join(str(g) for g in (s.get("glosses") or []) if g)
                if word and glosses:
                    _try_lex("kaikki.org (en.wiktionary Oct 2026)", word, glosses, pos=pos, license_str="CC BY-SA 4.0")
                for ex in s.get("examples") or []:
                    ex_ks = str(ex.get("text", ""))
                    ex_en = str(ex.get("english") or ex.get("translation") or "")
                    if ex_ks and ex_en:
                        _try_par("kaikki.org examples (CC BY-SA 4.0)", ex_en, ex_ks, license_str="CC BY-SA 4.0")

    # --- 12. OPUS (wikimedia v20260327, translatewiki v2026-07-01, GNOME v1) ---
    for zname, src_lbl in [
        ("wikimedia_en_ks.zip", "OPUS/wikimedia-v20260327"),
        ("translatewiki_en_ks.zip", "OPUS/translatewiki-v2026-07-01"),
        ("gnome_en_ks.zip", "OPUS/GNOME-v1"),
    ]:
        zp = RAW_OPUS / zname
        if not zp.exists():
            continue
        with zipfile.ZipFile(zp, "r") as z:
            names = z.namelist()
            en_name = next((n for n in names if n.endswith(".en")), None)
            ks_name = next((n for n in names if n.endswith(".ks")), None)
            if not en_name or not ks_name:
                continue
            en_lines = z.read(en_name).decode("utf-8", errors="replace").splitlines()
            ks_lines = z.read(ks_name).decode("utf-8", errors="replace").splitlines()
            for en, ks in zip(en_lines, ks_lines):
                _try_par(src_lbl, en, ks, license_str="CC BY-SA/OPUS")

    # Write outputs
    def _dump(fn: str, rows: list[dict[str, Any]]) -> None:
        (OUT_DIR / fn).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""), encoding="utf-8")

    _dump("round8_cpt_new.jsonl", cpt_out)
    _dump("round8_parallel_en_ks_new.jsonl", par_out)
    _dump("round8_news_ks_arab.jsonl", news_out)
    _dump("round8_sft_new.jsonl", sft_out)
    _dump("round8_lexicon_new.jsonl", lex_out)

    # Hard assertion: ZERO Devanagari or Sharada anywhere across ALL Round 8 outputs!
    for fn in ("round8_cpt_new.jsonl", "round8_parallel_en_ks_new.jsonl", "round8_news_ks_arab.jsonl", "round8_sft_new.jsonl", "round8_lexicon_new.jsonl"):
        if DEV_SHRD_RE.search((OUT_DIR / fn).read_text(encoding="utf-8")):
            raise RuntimeError(f"STRICT PURITY VIOLATION: Devanagari/Sharada in {fn}")

    totals = {
        "round8_cpt_new": {"rows": len(cpt_out), "words": sum(r["word_count"] for r in cpt_out)},
        "round8_parallel_en_ks_new": {"rows": len(par_out), "words": sum(r["word_count"] for r in par_out)},
        "round8_news_ks_arab": {"rows": len(news_out), "words": sum(r["word_count"] for r in news_out)},
        "round8_sft_new": {"rows": len(sft_out), "words": sum(len(ARAB_WORD_RE.findall(" ".join(m["content"] for m in r["messages"] if m["role"] == "assistant"))) for r in sft_out)},
        "round8_lexicon_new": {"rows": len(lex_out), "words": sum(len(ARAB_WORD_RE.findall(r["kashmiri"])) for r in lex_out)},
    }
    grand_rows = sum(v["rows"] for v in totals.values())
    grand_words = sum(v["words"] for v in totals.values())
    manifest = {
        "round": 8,
        "script": "ks-Arab (strictly Perso-Arabic Kashmiri; 0 Devanagari/Sharada/Urdu/phone8+)",
        "deduped_against": ["local hf_perso_arabic_v2 (91,549 rows)", "PR #54 (122,660 net-new rows)", "all local eval suites (exact + 8-gram)"],
        "totals": totals,
        "grand_new_rows": grand_rows,
        "grand_new_words": grand_words,
        "per_source": {k: dict(v) for k, v in stats.items()},
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
