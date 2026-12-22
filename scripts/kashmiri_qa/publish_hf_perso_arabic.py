#!/usr/bin/env python3
"""Export & upload strictly Perso-Arabic Kashmiri Uqab 1.1 dataset to Hugging Face Hub.

Guardrails:
  - Reads only from `data/uqab_11/` (never touches `data/uqab_10/` or `outputs/uqab_10/`).
  - Enforces STRICT Perso-Arabic Kashmiri purity across exported splits:
      * 0 Devanagari (U+0900-U+097F) anywhere in prompts, targets, CPT, or lexicon
        (excludes Hindi-Devanagari `coril_hi_ks`, `dev_to_ks_script`, and multiscript files)
      * 0 Sharada / Sharada Supplement (U+11180-U+111DF, U+11B60-U+11B67)
      * 0 other Indic scripts (U+0980-U+0DFF)
      * 0 r12a-forbidden chars (ځ U+0681, ݬ U+076C, ࢡ U+08A1)
      * 0 unnormalized Arabic chars (ك/ي/ى/ه/ة) and 0 Urdu-only chars (ۃ/ۓ/detached U+0653;
        ں allowed only in verified Kashmiri tokens like اٟں)
      * 0 printf/UI placeholders (%d, %s, $1, etc.)
      * NFC canonicalization via `canonicalize_kashmiri()` (r12a v32 aligned)
      * Contamination blocking against held-out probes, `ud-kashmiri-zaan`, `opus-eval`,
        and `user-reviewed-heldout-grammar.json`
  - Upload uses `HF_TOKEN` from environment (never hardcoded or printed). Supports
    `huggingface_hub` if installed, or pure-Python stdlib HF Hub API upload otherwise.
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import (
    canonicalize_kashmiri,
    exact_fingerprint,
)
from scripts.kashmiri_qa.scorer import (
    VALID_FINAL_GHUNNA_TOKENS,
    compute_diacritic_density,
    detect_ocr_garbage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC_DIR = REPO_ROOT / "data" / "uqab_11"
DEFAULT_OUT_DIR = REPO_ROOT / "data" / "uqab_11" / "hf_perso_arabic"
DEFAULT_REPO_ID = "Sameer0313/uqab-11-kashmiri-perso-arabic"

# Strict script / char checks for Perso-Arabic-only export
DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
SHARADA_RE = re.compile(r"[\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC_RE = re.compile(r"[\u0980-\u0dff]")
R12A_FORBIDDEN_RE = re.compile(r"[\u0681\u076c\u08a1]")
NON_KS_ARABIC_RE = re.compile(r"[\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653]")
NOON_GHUNNA_RE = re.compile(r"\u06ba")
FORMAT_PLACEHOLDER_RE = re.compile(r"(?:%(?:[0-9]+\$)?[dsifux]|(?<!\w)\$[0-9]+(?!\w)|\{\{[^{}]*\}\})")

EXCLUDED_SOURCES = frozenset({"coril_hi_ks", "dev_to_ks_script"})


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _canon(text: str) -> str:
    return canonicalize_kashmiri(text)["normalized"]


def _check_strict_perso_arabic(text: str, *, allow_bad_noon: bool = False) -> list[str]:
    """Return list of failure reasons if text violates Perso-Arabic-only constraints."""
    reasons: list[str] = []
    if DEVANAGARI_RE.search(text):
        reasons.append("devanagari")
    if SHARADA_RE.search(text):
        reasons.append("sharada")
    if OTHER_INDIC_RE.search(text):
        reasons.append("other_indic")
    if R12A_FORBIDDEN_RE.search(text):
        reasons.append("r12a_forbidden")
    if NON_KS_ARABIC_RE.search(text):
        reasons.append("non_ks_arabic_or_urdu_char")
    if not allow_bad_noon and NOON_GHUNNA_RE.search(text):
        bad = 0
        for tok in text.split():
            cleaned = tok.strip("،۔؟!.,:«»\"'()[]")
            if "\u06ba" in cleaned and cleaned not in VALID_FINAL_GHUNNA_TOKENS:
                bad += 1
        if bad > 0:
            reasons.append("urdu_noon_ghunna")
    if FORMAT_PLACEHOLDER_RE.search(text):
        reasons.append("format_placeholder")
    return reasons


def _load_block_fingerprints(repo_root: Path, src_dir: Path) -> set[str]:
    """Collect exact fingerprints of held-out / eval items to guarantee zero leakage."""
    blocked: set[str] = set()

    def _add(txt: str | None) -> None:
        if not txt or not isinstance(txt, str):
            return
        t = txt.strip()
        if not t:
            return
        blocked.add(exact_fingerprint(t))
        blocked.add(t.lower())

    for row in _iter_jsonl(src_dir / "heldout_probes.jsonl"):
        _add(row.get("prompt"))

    for rel in [
        "training-data/ud-kashmiri-zaan/evaluation.jsonl",
        "training-data/opus-en-ks/evaluation-silver.jsonl",
    ]:
        p = repo_root / rel
        if p.exists():
            for row in _iter_jsonl(p):
                for k in ("en", "english", "source", "ks", "kashmiri", "target", "prompt", "text"):
                    _add(row.get(k))
                if isinstance(row.get("messages"), list):
                    for m in row["messages"]:
                        _add(m.get("content"))

    held_gram = repo_root / "training-data/user-reviewed-heldout-grammar.json"
    if held_gram.exists():
        data = json.loads(held_gram.read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else data.get("examples", data.get("items", []))
        for row in items:
            if isinstance(row, dict):
                for k in ("en", "english", "roman", "romanized", "ks", "kashmiri", "prompt"):
                    _add(row.get(k))

    return blocked


def _is_blocked(texts: list[str], blocked: set[str]) -> bool:
    for t in texts:
        if not t:
            continue
        if exact_fingerprint(t) in blocked or t.strip().lower() in blocked:
            return True
    return False


def _audit_exported_rows(rows: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    dev = shrd = indic = forb = non_ks = ghunna = placeholder = non_nfc = 0
    total_words = 0
    total_marks = 0
    for r in rows:
        if mode == "sft":
            full_txts = [m["content"] for m in r["messages"]]
            ks_txts = [m["content"] for m in r["messages"] if m["role"] == "assistant"]
        elif mode == "dpo":
            full_txts = [r["prompt"], r["chosen"]]
            ks_txts = [r["chosen"]]
        elif mode == "cpt":
            full_txts = [r["text"]]
            ks_txts = [r["text"]]
        elif mode == "lexicon":
            full_txts = [r["kashmiri"], r.get("definition_ks", ""), r.get("definition_en", "")]
            ks_txts = [r["kashmiri"]] + ([r["definition_ks"]] if r.get("definition_ks") else [])
        else:
            raise ValueError(mode)

        joined_all = "\n".join(full_txts)
        if DEVANAGARI_RE.search(joined_all):
            dev += 1
        if SHARADA_RE.search(joined_all):
            shrd += 1
        if OTHER_INDIC_RE.search(joined_all):
            indic += 1
        if FORMAT_PLACEHOLDER_RE.search(joined_all):
            placeholder += 1

        joined_ks = "\n".join(ks_txts)
        if R12A_FORBIDDEN_RE.search(joined_ks):
            forb += 1
        if NON_KS_ARABIC_RE.search(joined_ks):
            non_ks += 1
        if NOON_GHUNNA_RE.search(joined_ks):
            for tok in joined_ks.split():
                if "\u06ba" in tok.strip("،۔؟!.,:«»\"'()[]") and tok.strip("،۔؟!.,:«»\"'()[]") not in VALID_FINAL_GHUNNA_TOKENS:
                    ghunna += 1
                    break
        if joined_ks != unicodedata.normalize("NFC", joined_ks):
            non_nfc += 1
        d = compute_diacritic_density(joined_ks)
        total_words += d["arabic_words"]
        total_marks += d["diacritic_marks"]

    return {
        "rows": len(rows),
        "devanagari_hits": dev,
        "sharada_hits": shrd,
        "other_indic_hits": indic,
        "r12a_forbidden_hits": forb,
        "non_ks_arabic_or_urdu_hits": non_ks,
        "urdu_noon_ghunna_hits": ghunna,
        "format_placeholder_hits": placeholder,
        "non_nfc_rows": non_nfc,
        "avg_marks_per_word": round(total_marks / total_words, 4) if total_words else 0.0,
        "total_kashmiri_words": total_words,
    }


def _build_dataset_card(repo_id: str, manifest: dict[str, Any]) -> str:
    aud = manifest["audit"]
    src_counts = manifest["source_breakdown"]

    def _fmt_src(key: str) -> str:
        items = sorted(src_counts.get(key, {}).items(), key=lambda kv: -kv[1])
        return ", ".join(f"`{k}` ({v:,})" for k, v in items[:12]) or "—"

    return f"""---
language:
- ks
language_bcp47:
- ks-Arab
license:
- cc-by-sa-4.0
pretty_name: Uqab 1.1 Kashmiri (Perso-Arabic Only)
size_categories:
- 10K<n<100K
task_categories:
- text-generation
- translation
- text2text-generation
tags:
- kashmiri
- koshur
- perso-arabic
- ks-arab
- nastaliq
- diacritics
- sft
- dpo
- cpt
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
- config_name: cpt
  data_files:
  - split: train
    path: data/cpt.jsonl
- config_name: lexicon
  data_files:
  - split: train
    path: data/lexicon.jsonl
---

# Uqab 1.1 Kashmiri Dataset (Strictly Perso-Arabic / `ks-Arab`)

Clean, Unicode-canonicalized, strictly **Perso-Arabic script (`ks-Arab`)** Kashmiri dataset built by the **Uqab 1.1 Quality Gate & Data Factory** (`sameerahmad86232/cipher`), aligned with the [r12a Kashmiri Arabic orthography specification v32](https://r12a.github.io/scripts/arab/ks.html).

> **Script guarantee:** This release contains **zero Devanagari**, **zero Sharada**, **zero other Indic scripts**, **zero r12a-forbidden characters** (`ځ`, `ݬ`, `ࢡ`), and **zero unnormalized Arabic/Urdu substitution characters** (`ك`, `ي`, `ى`, `ه`, `ة`, `ۃ`, `ۓ`, detached `U+0653`, or non-Kashmiri `ں`) across all exported Kashmiri fields (and zero Devanagari/Sharada anywhere in prompts as well). Hindi-Devanagari source translation pairs (`coril_hi_ks`), Devanagari-script conversion pairs (`dev_to_ks_script`), and multiscript Devanagari/Sharada tables were intentionally **excluded** from this Perso-Arabic-only repo.

## Splits & Verified Purity Audit

| Config | File | Rows | Kashmiri Words | Avg Marks/Word | Devanagari | Sharada | Other Indic | r12a Forbidden | Non-KS Arabic/Urdu |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `sft_gold` | `data/sft_gold.jsonl` | {aud['sft_gold']['rows']:,} | {aud['sft_gold']['total_kashmiri_words']:,} | {aud['sft_gold']['avg_marks_per_word']:.3f} | {aud['sft_gold']['devanagari_hits']} | {aud['sft_gold']['sharada_hits']} | {aud['sft_gold']['other_indic_hits']} | {aud['sft_gold']['r12a_forbidden_hits']} | {aud['sft_gold']['non_ks_arabic_or_urdu_hits']} |
| `sft_silver` | `data/sft_silver.jsonl` | {aud['sft_silver']['rows']:,} | {aud['sft_silver']['total_kashmiri_words']:,} | {aud['sft_silver']['avg_marks_per_word']:.3f} | {aud['sft_silver']['devanagari_hits']} | {aud['sft_silver']['sharada_hits']} | {aud['sft_silver']['other_indic_hits']} | {aud['sft_silver']['r12a_forbidden_hits']} | {aud['sft_silver']['non_ks_arabic_or_urdu_hits']} |
| `dpo` | `data/dpo.jsonl` | {aud['dpo']['rows']:,} | {aud['dpo']['total_kashmiri_words']:,} | {aud['dpo']['avg_marks_per_word']:.3f} | {aud['dpo']['devanagari_hits']} | {aud['dpo']['sharada_hits']} | {aud['dpo']['other_indic_hits']} | {aud['dpo']['r12a_forbidden_hits']} | {aud['dpo']['non_ks_arabic_or_urdu_hits']} |
| `cpt` | `data/cpt.jsonl` | {aud['cpt']['rows']:,} | {aud['cpt']['total_kashmiri_words']:,} | {aud['cpt']['avg_marks_per_word']:.3f} | {aud['cpt']['devanagari_hits']} | {aud['cpt']['sharada_hits']} | {aud['cpt']['other_indic_hits']} | {aud['cpt']['r12a_forbidden_hits']} | {aud['cpt']['non_ks_arabic_or_urdu_hits']} |
| `lexicon` | `data/lexicon.jsonl` | {aud['lexicon']['rows']:,} | {aud['lexicon']['total_kashmiri_words']:,} | {aud['lexicon']['avg_marks_per_word']:.3f} | {aud['lexicon']['devanagari_hits']} | {aud['lexicon']['sharada_hits']} | {aud['lexicon']['other_indic_hits']} | {aud['lexicon']['r12a_forbidden_hits']} | {aud['lexicon']['non_ks_arabic_or_urdu_hits']} |

*(Note: in `dpo`, `chosen` responses are audited above as strictly pure Perso-Arabic Kashmiri; `rejected` responses intentionally contain Urdu drift, missing diacritics, wrong copulas, or script leakage so DPO penalizes them.)*

## Source Breakdown

- **`sft_gold`**: {_fmt_src('sft_gold')}
- **`sft_silver`**: {_fmt_src('sft_silver')}
- **`dpo`**: {_fmt_src('dpo')}
- **`cpt`**: {_fmt_src('cpt')}
- **`lexicon`**: {_fmt_src('lexicon')}

## Normalization & Filtering Pipeline

1. **Unicode canonicalization (`r12a` v32)**: Fixes presentation forms, `ك/ي/ى/ه/ۓ`, `ۆ→وٚ`, `ێ→یٚ`, `ٳ→اٟ`, `ٮ۪→ؠ`, stuttered marks, and applies NFC while preserving Kashmiri `ٲ`, `ٔ`, `ٕ`, `ٖ`, `ٗ`, `ٚ`, `ٟ`, `ؠ`, `ۄ`, `ےٚ`, `ؤ`, `أ`, `إ`, `ۂ`, and `ZWNJ` after coda `ؠ`/`ۍ`.
2. **Script & OCR Quality Gate**: Rejects Urdu/Devanagari/Sharada/Indic leakage, standalone invalid `ھ`, Urdu function-word drift, low diacritic density, placeholder text, markup/URLs, printf templates (`%s`, `%d`, `$1`), and repeated-token OCR garbage.
3. **Deduplication**: Exact + skeletal + capped-bucket SimHash/Jaccard deduplication within each split.
4. **Contamination blocking**: Strictly excludes exact/normalized overlap with `heldout_probes.jsonl`, `ud-kashmiri-zaan/evaluation.jsonl`, `opus-en-ks/evaluation-silver.jsonl`, and `user-reviewed-heldout-grammar.json`.

## Usage

```python
from datasets import load_dataset

sft_gold = load_dataset("{repo_id}", "sft_gold", split="train")
sft_silver = load_dataset("{repo_id}", "sft_silver", split="train")
dpo = load_dataset("{repo_id}", "dpo", split="train")
cpt = load_dataset("{repo_id}", "cpt", split="train")
lexicon = load_dataset("{repo_id}", "lexicon", split="train")
```

## Provenance & Licensing

This curated compilation combines open Kashmiri sources — including Kashmiri Wikipedia (`CC BY-SA 4.0`), English & Kashmiri Wiktionary (`CC BY-SA 4.0`), r12a Kashmiri orthography examples (`CC-BY`), OPUS En–Ks parallel data, and owner-reviewed Cipher/Uqab Kashmiri grammar, vocabulary, and preference pairs. Downstream users must retain the original source attributions (`source` field) and respect `CC BY-SA 4.0` share-alike terms where applicable.
"""


def build_export(
    src_dir: Path = DEFAULT_SRC_DIR,
    out_dir: Path = DEFAULT_OUT_DIR,
    repo_id: str = DEFAULT_REPO_ID,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    blocked = _load_block_fingerprints(repo_root, src_dir)
    rejected = Counter()
    src_breakdown: dict[str, Counter[str]] = {k: Counter() for k in ("sft_gold", "sft_silver", "dpo", "cpt", "lexicon")}

    # --- 1. SFT Gold (strictly Perso-Arabic Kashmiri; zero Devanagari/Sharada in prompts OR targets) ---
    sft_gold: list[dict[str, Any]] = []
    seen_sft: set[str] = set()

    def _add_sft(target_list: list[dict[str, Any]], split_key: str, row: dict[str, Any], default_src: str) -> None:
        src = str(row.get("source") or default_src)
        if src in EXCLUDED_SOURCES or row.get("task") == "dev_to_ks_script":
            rejected[f"{split_key}:excluded_source:{src}"] += 1
            return
        msgs = row.get("messages")
        if not isinstance(msgs, list) or len(msgs) < 2:
            rejected[f"{split_key}:bad_messages"] += 1
            return
        clean_msgs: list[dict[str, str]] = []
        all_txts: list[str] = []
        asst_txts: list[str] = []
        for m in msgs:
            role = str(m.get("role", ""))
            content = str(m.get("content", "")).strip()
            if not content or role not in {"system", "user", "assistant"}:
                rejected[f"{split_key}:empty_or_bad_role"] += 1
                return
            if role == "assistant":
                content = _canon(content)
                errs = _check_strict_perso_arabic(content)
                if errs:
                    rejected[f"{split_key}:asst_{errs[0]}"] += 1
                    return
                if detect_ocr_garbage(content)["is_garbage"]:
                    rejected[f"{split_key}:asst_ocr_garbage"] += 1
                    return
                asst_txts.append(content)
            else:
                # Prompts may be English, Romanized Kashmiri, or Perso-Arabic Kashmiri — NEVER Devanagari/Sharada/other Indic
                if DEVANAGARI_RE.search(content):
                    rejected[f"{split_key}:prompt_devanagari"] += 1
                    return
                if SHARADA_RE.search(content):
                    rejected[f"{split_key}:prompt_sharada"] += 1
                    return
                if OTHER_INDIC_RE.search(content):
                    rejected[f"{split_key}:prompt_other_indic"] += 1
                    return
                if FORMAT_PLACEHOLDER_RE.search(content):
                    rejected[f"{split_key}:prompt_placeholder"] += 1
                    return
                if role == "system":
                    content = _canon(content)
                elif re.search(r"[\u0600-\u06ff]", content):
                    content = _canon(content)
            clean_msgs.append({"role": role, "content": content})
            all_txts.append(content)

        if not asst_txts:
            rejected[f"{split_key}:no_assistant"] += 1
            return
        check_txts = [m["content"] for m in clean_msgs if m["role"] in {"user", "assistant"}]
        if _is_blocked(check_txts, blocked):
            rejected[f"{split_key}:blocked_contamination"] += 1
            return
        dedup_key = exact_fingerprint("\n".join(m["role"] + ":" + m["content"] for m in clean_msgs if m["role"] != "system"))
        if dedup_key in seen_sft:
            rejected[f"{split_key}:duplicate"] += 1
            return
        seen_sft.add(dedup_key)
        task = str(row.get("task") or row.get("category") or "sft")
        target_list.append({
            "messages": clean_msgs,
            "source": src,
            "task": task,
            "tier": "gold" if split_key == "sft_gold" else "silver",
        })
        src_breakdown[split_key][src] += 1

    # Targeted fixes go first into gold
    for r in _iter_jsonl(src_dir / "targeted_sft.jsonl"):
        _add_sft(sft_gold, "sft_gold", r, "uqab11_targeted")
    for r in _iter_jsonl(src_dir / "gold_sft.jsonl"):
        _add_sft(sft_gold, "sft_gold", r, "uqab11_gold")

    # External SFT expansion: route high-diacritic Wiktionary/r12a vocab into gold, Wikipedia Q&A by tier
    for r in _iter_jsonl(src_dir / "external_sft_expansion.jsonl"):
        task = str(r.get("task") or "")
        if task == "dev_to_ks_script":
            rejected["sft_ext:excluded_dev_to_ks_script"] += 1
            continue
        if task in {"en_to_ks_vocab", "roman_to_ks_vocab"} or r.get("tier") == "gold":
            _add_sft(sft_gold, "sft_gold", r, str(r.get("source") or "external"))
        else:
            # Collected into silver below
            pass

    # --- 2. SFT Silver (strictly Perso-Arabic Kashmiri; zero Devanagari/Sharada) ---
    sft_silver: list[dict[str, Any]] = []
    for r in _iter_jsonl(src_dir / "silver_sft.jsonl"):
        _add_sft(sft_silver, "sft_silver", r, "uqab11_silver")
    for r in _iter_jsonl(src_dir / "external_sft_expansion.jsonl"):
        task = str(r.get("task") or "")
        if task == "dev_to_ks_script":
            continue
        if not (task in {"en_to_ks_vocab", "roman_to_ks_vocab"} or r.get("tier") == "gold"):
            _add_sft(sft_silver, "sft_silver", r, str(r.get("source") or "external"))

    # --- 3. DPO (chosen strictly Perso-Arabic Kashmiri) ---
    dpo_rows: list[dict[str, Any]] = []
    seen_dpo: set[str] = set()
    for r in _iter_jsonl(src_dir / "dpo_pairs.jsonl"):
        prompt = str(r.get("prompt", "")).strip()
        chosen = _canon(str(r.get("chosen", "")).strip())
        rejected_txt = str(r.get("rejected", "")).strip()
        if not prompt or not chosen or not rejected_txt:
            rejected["dpo:incomplete"] += 1
            continue
        if DEVANAGARI_RE.search(prompt) or SHARADA_RE.search(prompt) or OTHER_INDIC_RE.search(prompt):
            rejected["dpo:prompt_non_ks_indic"] += 1
            continue
        errs = _check_strict_perso_arabic(chosen)
        if errs:
            rejected[f"dpo:chosen_{errs[0]}"] += 1
            continue
        if _is_blocked([prompt, chosen], blocked):
            rejected["dpo:blocked_contamination"] += 1
            continue
        dk = exact_fingerprint(prompt + "\0" + chosen)
        if dk in seen_dpo:
            rejected["dpo:duplicate"] += 1
            continue
        seen_dpo.add(dk)
        src = str(r.get("source") or "uqab11_dpo")
        dpo_rows.append({
            "prompt": _canon(prompt) if re.search(r"[\u0600-\u06ff]", prompt) else prompt,
            "chosen": chosen,
            "rejected": rejected_txt,
            "category": str(r.get("category") or "quality"),
            "source": src,
        })
        src_breakdown["dpo"][src] += 1

    # --- 4. CPT Monolingual Perso-Arabic Kashmiri ---
    cpt_rows: list[dict[str, Any]] = []
    seen_cpt: set[str] = set()

    def _add_cpt(text: str, src: str, tier: str) -> None:
        t = _canon(text.strip())
        if len(t.split()) < 4:
            rejected["cpt:too_short"] += 1
            return
        errs = _check_strict_perso_arabic(t)
        if errs:
            rejected[f"cpt:{errs[0]}"] += 1
            return
        if detect_ocr_garbage(t)["is_garbage"]:
            rejected["cpt:ocr_garbage"] += 1
            return
        if _is_blocked([t], blocked):
            rejected["cpt:blocked_contamination"] += 1
            return
        fk = exact_fingerprint(t)
        if fk in seen_cpt:
            rejected["cpt:duplicate"] += 1
            return
        seen_cpt.add(fk)
        dens = compute_diacritic_density(t)
        cpt_rows.append({
            "text": t,
            "source": src,
            "tier": tier,
            "marks_per_word": dens["marks_per_word"],
            "word_count": dens["arabic_words"],
        })
        src_breakdown["cpt"][src] += 1

    for r in _iter_jsonl(src_dir / "cpt_clean.jsonl"):
        _add_cpt(str(r.get("text", "")), str(r.get("source") or "cpt_clean"), str(r.get("tier") or "silver"))
    for r in _iter_jsonl(src_dir / "wikimedia" / "ks_wikipedia_clean.jsonl"):
        _add_cpt(str(r.get("text", "")), "ks.wikipedia.org (CC BY-SA 4.0)", str(r.get("tier") or "silver"))

    # --- 5. Lexicon (strictly Perso-Arabic headwords & Kashmiri definitions; Devanagari stripped) ---
    lex_rows: list[dict[str, Any]] = []
    seen_lex: set[str] = set()

    def _add_lex(ks: str, def_en: str, def_ks: str, pos: str, gender: str, src: str, is_proverb: bool = False) -> None:
        k = _canon(ks.strip())
        if not k:
            return
        errs = _check_strict_perso_arabic(k)
        if errs:
            rejected[f"lex:{errs[0]}"] += 1
            return
        dk = ""
        if def_ks:
            dk = _canon(def_ks.strip())
            errs_d = _check_strict_perso_arabic(dk)
            if errs_d:
                rejected[f"lex:def_ks_{errs_d[0]}"] += 1
                return
        de = def_en.strip()
        if DEVANAGARI_RE.search(de) or SHARADA_RE.search(de) or OTHER_INDIC_RE.search(de):
            rejected["lex:def_en_indic"] += 1
            return
        if FORMAT_PLACEHOLDER_RE.search(de):
            rejected["lex:def_en_placeholder"] += 1
            return
        if _is_blocked([k, de], blocked):
            rejected["lex:blocked_contamination"] += 1
            return
        fp = exact_fingerprint(k) + "\0" + (de.lower() or exact_fingerprint(dk))
        if fp in seen_lex:
            rejected["lex:duplicate"] += 1
            return
        seen_lex.add(fp)
        dens = compute_diacritic_density(k)
        lex_rows.append({
            "kashmiri": k,
            "definition_en": de,
            "definition_ks": dk,
            "pos": pos.strip(),
            "gender": gender.strip(),
            "is_proverb": bool(is_proverb),
            "marks_per_word": dens["marks_per_word"],
            "source": src,
        })
        src_breakdown["lexicon"][src] += 1

    for r in _iter_jsonl(src_dir / "clean_lexicon.jsonl"):
        _add_lex(
            str(r.get("kashmiri") or r.get("k") or r.get("word") or ""),
            str(r.get("english") or r.get("e") or r.get("definition") or ""),
            "",
            str(r.get("pos") or ""),
            str(r.get("gender") or ""),
            str(r.get("source") or "server-data/lexicon.json"),
        )
    for r in _iter_jsonl(src_dir / "external_lexicon_new.jsonl"):
        _add_lex(
            str(r.get("k") or ""),
            str(r.get("e") or ""),
            "",
            str(r.get("pos") or ""),
            str(r.get("gender") or ""),
            str(r.get("source") or "external_lexicon"),
        )
    for r in _iter_jsonl(src_dir / "wikimedia" / "en_wiktionary_kashmiri_clean.jsonl"):
        _add_lex(
            str(r.get("k") or ""),
            str(r.get("e") or ""),
            "",
            str(r.get("pos") or ""),
            str(r.get("gender") or ""),
            str(r.get("source") or "en.wiktionary.org (CC BY-SA 4.0)"),
            is_proverb="proverb" in str(r.get("pos") or "").lower(),
        )
    for r in _iter_jsonl(src_dir / "wikimedia" / "ks_wiktionary_clean.jsonl"):
        _add_lex(
            str(r.get("k") or ""),
            "",
            str(r.get("ks_def") or ""),
            str(r.get("pos_ks") or ""),
            str(r.get("gender") or ""),
            str(r.get("source") or "ks.wiktionary.org (CC BY-SA 4.0)"),
            is_proverb=bool(r.get("is_proverb")),
        )
    for r in _iter_jsonl(src_dir / "r12a" / "r12a_ks_terms_clean.jsonl"):
        _add_lex(
            str(r.get("k") or ""),
            str(r.get("e") or ""),
            "",
            "",
            "",
            str(r.get("source") or "r12a/ks-examples.js (CC-BY)"),
        )

    # Write dataset package
    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(data_dir / "sft_gold.jsonl", sft_gold)
    _write_jsonl(data_dir / "sft_silver.jsonl", sft_silver)
    _write_jsonl(data_dir / "dpo.jsonl", dpo_rows)
    _write_jsonl(data_dir / "cpt.jsonl", cpt_rows)
    _write_jsonl(data_dir / "lexicon.jsonl", lex_rows)

    audit = {
        "sft_gold": _audit_exported_rows(sft_gold, "sft"),
        "sft_silver": _audit_exported_rows(sft_silver, "sft"),
        "dpo": _audit_exported_rows(dpo_rows, "dpo"),
        "cpt": _audit_exported_rows(cpt_rows, "cpt"),
        "lexicon": _audit_exported_rows(lex_rows, "lexicon"),
    }

    # Hard assertion: refuse to export if ANY Devanagari/Sharada/Indic/forbidden leak remains!
    for split, metrics in audit.items():
        for bad_key in (
            "devanagari_hits",
            "sharada_hits",
            "other_indic_hits",
            "r12a_forbidden_hits",
            "non_ks_arabic_or_urdu_hits",
            "urdu_noon_ghunna_hits",
            "format_placeholder_hits",
            "non_nfc_rows",
        ):
            if metrics[bad_key] != 0:
                raise RuntimeError(f"STRICT PURITY VIOLATION in {split}: {bad_key}={metrics[bad_key]}")

    manifest = {
        "repo_id": repo_id,
        "script": "ks-Arab (strictly Perso-Arabic Kashmiri; zero Devanagari/Sharada)",
        "excluded_sources": sorted(EXCLUDED_SOURCES),
        "excluded_files": [
            "multiscript_aligned_ks.jsonl",
            "r12a/r12a_script_pairs.jsonl",
            "rejected_samples.jsonl",
        ],
        "audit": audit,
        "source_breakdown": {k: dict(v) for k, v in src_breakdown.items()},
        "rejected_counts": dict(rejected.most_common()),
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "README.md").write_text(_build_dataset_card(repo_id, manifest), encoding="utf-8")
    print(json.dumps({"out_dir": str(out_dir), "audit": audit, "top_rejected": rejected.most_common(12)}, ensure_ascii=False, indent=2))
    return manifest


def _hf_api_request(method: str, url: str, token: str, data: bytes | None = None, content_type: str = "application/json") -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read()
        raise RuntimeError(f"HF API {method} {url} failed with HTTP {exc.code}: {body.decode('utf-8', 'replace')[:500]}") from exc


def _upload_with_stdlib(export_dir: Path, repo_id: str, token: str, private: bool) -> dict[str, Any]:
    """Zero-dependency upload to Hugging Face Hub using REST commit/LFS endpoints."""
    # 1. Verify token & repo existence (create if missing)
    owner, _, name = repo_id.partition("/")
    if not name:
        raise ValueError(f"Expected owner/repo format, got {repo_id!r}")
    status_url = f"https://huggingface.co/api/datasets/{repo_id}"
    exists = False
    try:
        _hf_api_request("GET", status_url, token)
        exists = True
    except RuntimeError as exc:
        if "HTTP 404" not in str(exc):
            raise
    if not exists:
        # If owner is the signed-in user, omit organization (HF rejects personal username as org)
        _, whoami_body = _hf_api_request("GET", "https://huggingface.co/api/whoami-v2", token)
        whoami = json.loads(whoami_body.decode("utf-8"))
        username = whoami.get("name", "")
        create_body: dict[str, Any] = {"type": "dataset", "name": name, "private": private}
        if owner and owner != username:
            create_body["organization"] = owner
        _hf_api_request("POST", "https://huggingface.co/api/repos/create", token, json.dumps(create_body).encode("utf-8"))

    files = sorted(p for p in export_dir.rglob("*") if p.is_file())
    # 2. Preupload check to classify regular vs LFS files
    preupload_payload = {
        "files": [
            {
                "path": p.relative_to(export_dir).as_posix(),
                "size": p.stat().st_size,
                "sample": base64.b64encode(p.read_bytes()[:512]).decode("ascii"),
            }
            for p in files
        ]
    }
    _, pre_body = _hf_api_request(
        "POST",
        f"https://huggingface.co/api/datasets/{repo_id}/preupload/main",
        token,
        json.dumps(preupload_payload).encode("utf-8"),
    )
    pre_info = {f["path"]: f["uploadMode"] for f in json.loads(pre_body.decode("utf-8")).get("files", [])}

    # 3. Upload any LFS files first via batch API
    lfs_files = [p for p in files if pre_info.get(p.relative_to(export_dir).as_posix()) == "lfs"]
    lfs_meta: dict[str, tuple[str, int]] = {}
    if lfs_files:
        objs = []
        by_oid: dict[str, Path] = {}
        for p in lfs_files:
            raw = p.read_bytes()
            oid = hashlib.sha256(raw).hexdigest()
            rel = p.relative_to(export_dir).as_posix()
            lfs_meta[rel] = (oid, len(raw))
            objs.append({"oid": oid, "size": len(raw)})
            by_oid[oid] = p
        batch_req = json.dumps({
            "operation": "upload",
            "transfers": ["basic"],
            "objects": objs,
            "hash_algo": "sha256",
        }).encode("utf-8")
        _, batch_body = _hf_api_request(
            "POST",
            f"https://huggingface.co/datasets/{repo_id}.git/info/lfs/objects/batch",
            token,
            batch_req,
            content_type="application/vnd.git-lfs+json",
        )
        batch_resp = json.loads(batch_body.decode("utf-8"))
        for obj in batch_resp.get("objects", []):
            oid = obj["oid"]
            upload_action = obj.get("actions", {}).get("upload")
            if not upload_action:
                continue  # Already stored on HF LFS
            raw = by_oid[oid].read_bytes()
            up_req = urllib.request.Request(upload_action["href"], data=raw, method="PUT")
            for hk, hv in upload_action.get("header", {}).items():
                up_req.add_header(hk, hv)
            with urllib.request.urlopen(up_req, timeout=300) as resp:
                resp.read()
            verify_action = obj.get("actions", {}).get("verify")
            if verify_action:
                v_req = urllib.request.Request(
                    verify_action["href"],
                    data=json.dumps({"oid": oid, "size": len(raw)}).encode("utf-8"),
                    method="POST",
                )
                v_req.add_header("Content-Type", "application/vnd.git-lfs+json")
                for hk, hv in verify_action.get("header", {}).items():
                    v_req.add_header(hk, hv)
                with urllib.request.urlopen(v_req, timeout=60) as resp:
                    resp.read()

    # 4. Commit all files in one atomic NDJSON commit
    lines = [
        json.dumps({"key": "header", "value": {"summary": "Upload Uqab 1.1 strictly Perso-Arabic Kashmiri (ks-Arab) dataset"}})
    ]
    for p in files:
        rel = p.relative_to(export_dir).as_posix()
        if rel in lfs_meta:
            oid, size = lfs_meta[rel]
            lines.append(json.dumps({
                "key": "lfsFile",
                "value": {"path": rel, "algo": "sha256", "oid": oid, "size": size},
            }))
        else:
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            lines.append(json.dumps({
                "key": "file",
                "value": {"path": rel, "encoding": "base64", "content": b64},
            }))
    ndjson = ("\n".join(lines) + "\n").encode("utf-8")
    _, commit_body = _hf_api_request(
        "POST",
        f"https://huggingface.co/api/datasets/{repo_id}/commit/main",
        token,
        ndjson,
        content_type="application/x-ndjson",
    )
    return {"method": "stdlib_http", "repo_url": f"https://huggingface.co/datasets/{repo_id}", "files": len(files), "commit": json.loads(commit_body.decode("utf-8"))}


def upload_export(export_dir: Path, repo_id: str, private: bool = False) -> dict[str, Any]:
    token = os.environ.get("HF_TOKEN", "").strip()
    if not token:
        raise RuntimeError("HF_TOKEN is not set in the environment.")
    try:
        from huggingface_hub import HfApi  # type: ignore
    except ImportError:
        return _upload_with_stdlib(export_dir, repo_id, token, private)

    api = HfApi(token=token)
    api.create_repo(repo_id=repo_id, repo_type="dataset", private=private, exist_ok=True)
    res = api.upload_folder(
        repo_id=repo_id,
        repo_type="dataset",
        folder_path=str(export_dir),
        commit_message="Upload Uqab 1.1 strictly Perso-Arabic Kashmiri (ks-Arab) dataset",
    )
    return {"method": "huggingface_hub", "repo_url": f"https://huggingface.co/datasets/{repo_id}", "commit_url": str(res)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "upload", "all"])
    parser.add_argument("--src-dir", type=Path, default=DEFAULT_SRC_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--repo-id", type=str, default=DEFAULT_REPO_ID)
    parser.add_argument("--private", action="store_true", help="Create HF dataset repo as private")
    args = parser.parse_args()

    if args.action in ("build", "all"):
        build_export(src_dir=args.src_dir, out_dir=args.out_dir, repo_id=args.repo_id)
    if args.action in ("upload", "all"):
        res = upload_export(export_dir=args.out_dir, repo_id=args.repo_id, private=args.private)
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
