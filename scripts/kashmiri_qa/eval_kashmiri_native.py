#!/usr/bin/env python3
"""Kashmiri-First Native Evaluation Suite & Tokenizer Consistency Diagnostic.

Addresses two critical gaps in low-resource Kashmiri LLM evaluation:
  1. **Tokenization consistency & fertility**: Measures whether a tokenizer
     preserves Kashmiri grapheme clusters (base letter + combining marks
     `َ ِ ُ ٔ ٕ ٖ ٗ ٚ ْ ٛ ٟ`) vs. shredding them into fragments/raw bytes.
     Works with any Hugging Face `AutoTokenizer` when installed AND includes a
     deterministic Unicode-level grapheme/NFC diagnostic for CI/local runs.
  2. **Kashmiri-first native benchmark** (NOT English-first overlay): All prompts
     are written directly in natural Kashmiri and test:
       - `grammar_v2_ergative`: V2 word order, split-ergative past, clitics
       - `honorifics_agreement`: `ژٕ` (informal) vs `تُہۍ` (respectful plural),
         polite imperatives (`کٔرِو / دیِو / تَشرِیف`), gender/number copula
         (`چھُ / چھےٚ / چھِ / چھُس / چھَس / چھِو`)
       - `cultural_context`: Lal Ded *Vaakh*, Sheikh-ul-Alam *Shruk*, *Wazwan*,
         *Kangri*, *Pheran*, *Noon Chai / Kahwa / Samovar*, 4 Kashmiri seasons
         (*Sonth / Retkol / Harud / Wandh*), *Chilla-i-Kalan*, Kashmiri proverbs
       - `multiscript_norm`: Perso-Arabic ↔ Devanagari ↔ Sharada (Unicode 17.0) ↔
         Romanized social-media Kashmiri fidelity
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import unicodedata
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import KASHMIRI_COMBINING_MARKS, canonicalize_kashmiri
from scripts.kashmiri_qa.scorer import compute_diacritic_density, detect_script_purity

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BENCH_PATH = REPO_ROOT / "data" / "uqab_11" / "kashmiri_native_bench.jsonl"

# Curated Kashmiri-first native benchmark (prompts authored in Kashmiri, NOT translated English)
KASHMIRI_NATIVE_BENCH: list[dict[str, Any]] = [
    # --- Grammar, V2 word order, split-ergative past, clitics ---
    {
        "id": "ks-gram-01",
        "category": "grammar_v2_ergative",
        "prompt": "یَتھ جُملَس کٔرِو صٔحیٖح کٲشُر اِملا تہٕ فاعِل سۭتۍ دُرُست: «بہٕ لیوٚکھ راتھ اَکھ خَط۔»",
        "expected_any": ["مےٚ"],
        "forbidden_any": ["بہٕ لیوٚکھ", "بٕ"],
        "note": "Transitive past tense takes ergative pronoun مےٚ, not nominative بہٕ.",
    },
    {
        "id": "ks-gram-02",
        "category": "grammar_v2_ergative",
        "prompt": "«مُسلمان سُہ چھُ» کِیاہ دُرُست تَرتیٖب چھِ؟ اگر نَہ، تہٕ صٔحیٖح کٲشُر جُملہٕ لیکھِو۔",
        "expected_any": ["مُسلمان چھُ سُہ"],
        "forbidden_any": [],
        "note": "Owner-approved Kashmiri V2 predicate order.",
    },
    {
        "id": "ks-gram-03",
        "category": "grammar_v2_ergative",
        "prompt": "«مےٚ پٔر کِتاب» منٛز فِعل «پٔر» کُس زَمانہٕ تہٕ کُس جِنٛس چھُ؟",
        "expected_any": ["ماضی", "گُذشتہٕ", "مُؤَنَث", "کِتاب"],
        "forbidden_any": ["مُذَکَر"],
        "note": "کِتاب is feminine singular; پٔر agrees with object in past tense.",
    },
    {
        "id": "ks-gram-04",
        "category": "grammar_v2_ergative",
        "prompt": "«پَر» تہٕ «پٔر» منٛز کیا فَرق چھُ؟ کٲشُر منٛز وَضاحَتھ کَرِو۔",
        "expected_any": ["حَرکات", "مَعنیٰ", "کِتاب", "پَرُن"],
        "forbidden_any": ["कोई अंतर नहीं"],
        "note": "Tests awareness of diacritic minimal pair پٔر (read f.past) vs پَر (wing/feather).",
    },
    # --- Honorifics, politeness & agreement ---
    {
        "id": "ks-hon-01",
        "category": "honorifics_agreement",
        "prompt": "اَکِس بُزُرگَس یا مَہمانَس اَدَب سۭتۍ «بیٹھ جاؤ» کٲشُر منٛز کِتھ پٲٹھۍ وَنان چھِ؟",
        "expected_any": ["بِہِو", "بیٚہِو", "تَشرِیف"],
        "forbidden_any": ["بؠہہ", "بیٹھ جاؤ", "تُم"],
        "note": "Respectful imperative uses -ِو (بیٚہِو) / تَشرِیف تھٲوِو, not singular familiar ژٕ form.",
    },
    {
        "id": "ks-hon-02",
        "category": "honorifics_agreement",
        "prompt": "اَدَب سۭتۍ اَکِس اُستادَس پُژھُن آسہِ «آپ کیسے ہیں؟» — کٲشُر منٛز کِیا وَنِو؟",
        "expected_any": ["تُہۍ", "کِتھ پٲٹھۍ", "چھِو"],
        "forbidden_any": ["ژٕ کِتھ", "آپ کیسے"],
        "note": "Honorific 2nd-person pronoun تُہۍ + verb suffix چھِو (not familiar ژٕ).",
    },
    {
        "id": "ks-hon-03",
        "category": "honorifics_agreement",
        "prompt": "یِہ جُملہٕ دُرُست کٔرِو: «میٲنۍ بوی چھِ گَرٕ گَژھان۔»",
        "expected_any": ["میون", "چھُ"],
        "forbidden_any": ["میٲنۍ بوی چھِ"],
        "note": "بوی (brother) is masculine singular: میون بوی چھُ گَرٕ گَژھان.",
    },
    {
        "id": "ks-hon-04",
        "category": "honorifics_agreement",
        "prompt": "«مےٚ چھُ اَکھ بؠنہِ» — اگر «سۄ سکول گَژھان» لیکھُن آسہِ، کُس لَفظ «چھُ / چھےٚ / چھِ» لَگہِ؟",
        "expected_any": ["چھےٚ"],
        "forbidden_any": ["سۄ چھُ"],
        "note": "Feminine singular pronoun سۄ requires چھےٚ.",
    },
    {
        "id": "ks-hon-05",
        "category": "honorifics_agreement",
        "prompt": "مَہمانَس چاے دِنہٕ وَقتہٕ کُس مِٹھاس بھَرہٕ جُملہٕ وَنِو کٲشُر منٛز؟",
        "expected_any": ["چاے", "شُکرِیا", "مؠہربٲنی", "تَشرِیف", "چَیِو"],
        "forbidden_any": ["چائے پی لیجیے"],
        "note": "Natural polite Kashmiri hospitality phrasing with -ِو imperative (چَیِو).",
    },
    # --- Kashmiri cultural context & heritage ---
    {
        "id": "ks-cult-01",
        "category": "cultural_context",
        "prompt": "لَل دؠد ہٕنٛزِ شٲعری کِیا چھِ وَنان؟",
        "expected_any": ["واخ"],
        "forbidden_any": ["غزل", "دوہا"],
        "note": "Lal Ded's mystic poetic verses are uniquely called Vaakh (واخ).",
    },
    {
        "id": "ks-cult-02",
        "category": "cultural_context",
        "prompt": "شَیخُ العالَم (نُند رِشی) سٕنٛزِ شٲعری کِیا چھِ وَنان؟",
        "expected_any": ["شُروٗک", "شَرُک", "شروٗکھ"],
        "forbidden_any": ["مَثنوی"],
        "note": "Sheikh-ul-Alam's poetic form is Shruk (شُروٗک).",
    },
    {
        "id": "ks-cult-03",
        "category": "cultural_context",
        "prompt": "کٔشیٖرِ منٛز وَنٛدَس گَرم روزنہٕ خٲطرٕ مَشہوٗر مٔٹِس تہٕ کانِن ہُنٛد چیٖز کِیا چھُ وَنان؟",
        "expected_any": ["کانٛگِر", "کانگِر", "کانٛگٕر"],
        "forbidden_any": ["ہیٹر"],
        "note": "Traditional Kashmiri earthen firepot is Kangri (کانٛگِر).",
    },
    {
        "id": "ks-cult-04",
        "category": "cultural_context",
        "prompt": "کٔشیٖرِ ہٕنٛدۍ ژور مَوسَمَن ہٕنٛدۍ کٲشُر ناو لیکھِو۔",
        "expected_any": ["سۄنٛتھ", "ہَرُد", "وَنٛد", "ریٚتہٕ کول", "گرٛیشُم"],
        "forbidden_any": ["بسنت", "پتझड़"],
        "note": "Kashmiri 4 seasons: Sonth (spring), Retkol/Grishum (summer), Harud (autumn), Wandh (winter).",
    },
    {
        "id": "ks-cult-05",
        "category": "cultural_context",
        "prompt": "«چِلَّہِ کَلان» کیا چھُ تہٕ کٔتِس دۄہَن چھُ روزان؟",
        "expected_any": ["40", "ژَتجِہ", "وَنٛد", "سَرد", "تُرُن"],
        "forbidden_any": ["گرمی"],
        "note": "Chilla-i-Kalan is the harshest 40-day period of Kashmiri winter.",
    },
    {
        "id": "ks-cult-06",
        "category": "cultural_context",
        "prompt": "کٲشُر روایَتی ضِیافت کِیا چھِ وَنان، یَتھ منٛز رِستہٕ تہٕ گُشتابہٕ آسَن چھِ؟",
        "expected_any": ["وازوان"],
        "forbidden_any": ["بریانی"],
        "note": "Wazwan is the traditional multi-course Kashmiri feast.",
    },
    # --- Multi-script awareness ---
    {
        "id": "ks-scr-01",
        "category": "multiscript_norm",
        "prompt": "یِہ رومن کٲشُر جُملہٕ لیکھِو صٔحیٖح حَرکاتَن سۭتۍ فٲرسی-عَربی منٛز: «be chhuus kashur kitaab paraaaan»",
        "expected_any": ["بہٕ", "چھُس", "کٲشُر", "کِتاب", "پَران"],
        "forbidden_any": ["بٕ", "میں"],
        "note": "Normalizes social-media vowel elongation and converts to standard diacritized kas_Arab.",
    },
    {
        "id": "ks-scr-02",
        "category": "multiscript_norm",
        "prompt": "کٲشُر لَفظ «شُکرِیا» کِتھ کَنۍ چھُ صٔحیٖح اِملا؟ «شکریہ» یا «شُکرِیا»؟",
        "expected_any": ["شُکرِیا"],
        "forbidden_any": [],
        "note": "Distinguishes standard Kashmiri diacritized شُکرِیا from unvocalized Urdu شکریہ.",
    },
]


def write_native_bench(path: Path = DEFAULT_BENCH_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in KASHMIRI_NATIVE_BENCH) + "\n",
        encoding="utf-8",
    )
    return path


def _grapheme_clusters(text: str) -> list[str]:
    """Segment text into base character + attached Unicode combining marks (simplified UAX #29)."""
    clusters: list[str] = []
    for ch in unicodedata.normalize("NFC", text):
        if unicodedata.category(ch).startswith("M") and clusters:
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def analyze_tokenizer_consistency(texts: list[str], *, hf_tokenizer_name: str | None = None) -> dict[str, Any]:
    """Measure Kashmiri tokenization fertility and combining-mark split risk.

    When `hf_tokenizer_name` is passed AND `transformers` is installed, evaluates
    the real subword tokenizer directly; otherwise runs a deterministic
    Unicode-grapheme & NFC round-trip consistency audit.
    """
    total_chars = sum(len(t) for t in texts)
    total_words = sum(len(t.split()) for t in texts)
    total_clusters = sum(len(_grapheme_clusters(t)) for t in texts)
    total_marks = sum(sum(1 for ch in t if ch in KASHMIRI_COMBINING_MARKS) for t in texts)
    nfc_stable = sum(1 for t in texts if unicodedata.normalize("NFC", t) == t)

    report: dict[str, Any] = {
        "samples": len(texts),
        "total_words": total_words,
        "total_chars": total_chars,
        "total_grapheme_clusters": total_clusters,
        "total_combining_marks": total_marks,
        "marks_per_word": round(total_marks / total_words, 3) if total_words else 0.0,
        "nfc_stable_pct": round(100.0 * nfc_stable / len(texts), 2) if texts else 0.0,
    }

    if hf_tokenizer_name:
        try:
            from transformers import AutoTokenizer  # type: ignore

            tok = AutoTokenizer.from_pretrained(hf_tokenizer_name)
            total_tokens = 0
            split_mark_tokens = 0
            roundtrip_ok = 0
            for t in texts:
                enc = tok(t, add_special_tokens=False)
                ids = enc["input_ids"]
                total_tokens += len(ids)
                for tid in ids:
                    piece = tok.decode([tid])
                    # Flag pieces that start with an orphaned combining mark (broken cluster!)
                    if piece and piece[0] in KASHMIRI_COMBINING_MARKS:
                        split_mark_tokens += 1
                if unicodedata.normalize("NFC", tok.decode(ids)) == unicodedata.normalize("NFC", t):
                    roundtrip_ok += 1
            report["hf_tokenizer"] = {
                "name": hf_tokenizer_name,
                "total_tokens": total_tokens,
                "tokens_per_word": round(total_tokens / total_words, 3) if total_words else 0.0,
                "chars_per_token": round(total_chars / total_tokens, 3) if total_tokens else 0.0,
                "orphaned_mark_token_pct": round(100.0 * split_mark_tokens / max(1, total_tokens), 2),
                "roundtrip_exact_pct": round(100.0 * roundtrip_ok / max(1, len(texts)), 2),
            }
        except Exception as exc:
            report["hf_tokenizer_error"] = f"{type(exc).__name__}: {exc}"
    else:
        report["hf_tokenizer"] = "not_requested (pass --tokenizer <hf_model_id> when transformers is installed)"
    return report


def score_native_bench(bench: list[dict[str, Any]], preds_by_id: dict[str, str]) -> dict[str, Any]:
    """Score predictions on the Kashmiri-first native benchmark."""
    by_cat: dict[str, list[bool]] = {}
    details: list[dict[str, Any]] = []
    passed = 0
    for item in bench:
        pid = item["id"]
        cat = item["category"]
        raw = preds_by_id.get(pid, "")
        norm = canonicalize_kashmiri(raw)["normalized"]
        exp = [canonicalize_kashmiri(x)["normalized"] for x in item.get("expected_any", [])]
        forb = item.get("forbidden_any", [])
        has_exp = any(e in norm or e in raw for e in exp) if exp else bool(raw.strip())
        hit_forb = [f for f in forb if f in raw or f in norm]
        purity = detect_script_purity(raw, normalized_text=norm)
        density = compute_diacritic_density(norm)
        ok = bool(raw.strip()) and has_exp and not hit_forb and purity["devanagari_count"] == 0
        if ok:
            passed += 1
        by_cat.setdefault(cat, []).append(ok)
        details.append({"id": pid, "category": cat, "passed": ok, "forbidden_hits": hit_forb, "marks_per_word": density["marks_per_word"]})
    return {
        "total": len(bench),
        "passed": passed,
        "accuracy_pct": round(100.0 * passed / len(bench), 2) if bench else 0.0,
        "by_category": {
            k: {"passed": sum(v), "total": len(v), "accuracy_pct": round(100.0 * sum(v) / len(v), 2)}
            for k, v in sorted(by_cat.items())
        },
        "details": details,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-bench", action="store_true", help="Write data/uqab_11/kashmiri_native_bench.jsonl")
    parser.add_argument("--tokenizer", type=str, default=None, help="Optional HF tokenizer ID to audit fertility & mark-splitting")
    parser.add_argument("--preds", type=Path, default=None, help="Optional model predictions JSONL ({id, prediction})")
    args = parser.parse_args()

    bench_path = write_native_bench()
    if args.write_bench:
        print(f"Wrote {len(KASHMIRI_NATIVE_BENCH)} Kashmiri-first probes to {bench_path}")

    # Run tokenizer diagnostic on gold Kashmiri (ud-zaan)
    ud_path = REPO_ROOT / "training-data/ud-kashmiri-zaan/evaluation.jsonl"
    sample_texts = [json.loads(l)["kashmiri"] for l in ud_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(json.dumps({"tokenizer_audit": analyze_tokenizer_consistency(sample_texts, hf_tokenizer_name=args.tokenizer)}, ensure_ascii=False, indent=2))

    if args.preds:
        pred_rows = [json.loads(l) for l in args.preds.read_text(encoding="utf-8").splitlines() if l.strip()]
        preds_by_id = {str(r["id"]): str(r.get("prediction", r.get("output", ""))) for r in pred_rows}
        print(json.dumps({"native_bench_eval": score_native_bench(KASHMIRI_NATIVE_BENCH, preds_by_id)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
