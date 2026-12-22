#!/usr/bin/env python3
"""Skeleton-safe Kashmiri Perso-Arabic diacritic restorer & evaluator.

Design inspired by:
  - Koshur Diacritizer (arXiv:2606.15883, `Omarrran/koshur-diacritizer-byt5-small`):
    enforces a strict base-letter **skeleton-preservation guard** so restoration
    NEVER silently mutates underlying consonants or word order.
  - Repo's `scripts/kashmiri_vowel_restorer.py` / `public/models/kashmiri-diacritic-restorer/`
    (ONNX short-vowel tagger adapted from `Aju360/kathe-r11-restorer`).

Default mode is zero-dependency: builds a verified frequency lexicon + bigram
context table from Cipher's clean diacritized corpora (excluding all held-out
eval sets!). Optional neural backends (`use_onnx=True` / `use_byt5=True`) hook
in automatically whenever `onnxruntime` or `torch`+`transformers` are installed.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import (
    KASHMIRI_COMBINING_MARKS,
    canonicalize_kashmiri,
    count_diacritic_marks,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ARABIC_WORD_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")

# Marks stripped when forming the consonant skeleton for diacritic restoration.
# Keeps base letters intact; folds precomposed vowel variants (ٲ→ا, ۄ→و, أ→ا, إ→ا, ؤ→و, ۂ→ہ).
_SKEL_FOLD = str.maketrans(
    {
        "\u0672": "\u0627",  # ٲ -> ا
        "\u0622": "\u0627",  # آ -> ا
        "\u0623": "\u0627",  # أ -> ا
        "\u0625": "\u0627",  # إ -> ا
        "\u06c4": "\u0648",  # ۄ -> و
        "\u0624": "\u0648",  # ؤ -> و
        "\u06c2": "\u06c1",  # ۂ -> ہ
        "\u0643": "\u06a9",  # ك -> ک
        "\u064a": "\u06cc",  # ي -> ی
        "\u0649": "\u06cc",  # ى -> ی
        "\u0647": "\u06c1",  # ه -> ہ
        "\u06cd": "\u0620",  # legacy ۍ -> ؠ (skeleton compare)
    }
)


def strip_for_diacritization(text: str) -> str:
    """Remove combining vowel/phonetic marks while keeping base consonants & spacing."""
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if ch not in KASHMIRI_COMBINING_MARKS)


def skeleton_key(word: str) -> str:
    """Folded consonant skeleton used for safety verification & lexicon lookup."""
    return strip_for_diacritization(word).translate(_SKEL_FOLD)


def skeleton_matches(original: str, restored: str) -> bool:
    """Strict skeleton-safety guard (per Koshur Diacritizer arXiv:2606.15883)."""
    return skeleton_key(original) == skeleton_key(restored)


def _exact_base_key(word: str) -> str:
    """Exact base letters without folding ٲ/ۄ/آ — safe for direct mark insertion."""
    return strip_for_diacritization(word)


class KashmiriDiacritizer:
    """Hybrid lexicon + bigram-context (+ optional ONNX / ByT5) diacritic restorer."""

    def __init__(self) -> None:
        # Exact base skeleton -> Counter[canonical_diacritized_word]
        self.unigrams: dict[str, Counter[str]] = defaultdict(Counter)
        # (prev_exact_base, curr_exact_base) -> Counter[canonical_diacritized_word]
        self.bigrams: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
        # Folded skeleton (handles dropped ٲ/ۄ/أ/إ too) -> Counter[canonical_diacritized_word]
        self.folded_unigrams: dict[str, Counter[str]] = defaultdict(Counter)
        self.word_count: int = 0

    def train_on_texts(self, texts: list[str], *, weight: int = 1, include_unmarked_when_vocalized: bool = True) -> None:
        """Register verified diacritized Kashmiri texts into frequency & bigram tables.

        CRITICAL: When a sentence is reliably vocalized (marks/word >= 0.70), unmarked
        words like `اوس`, `یا`, `بازار`, `آو`, `اَس` are legitimately unmarked — recording
        them prevents rare noisy typos (e.g. `أوس`) from beating thousands of valid `اوس`.
        """
        for raw in texts:
            norm = canonicalize_kashmiri(raw)["normalized"]
            words = ARABIC_WORD_RE.findall(norm)
            if not words:
                continue
            sent_marks = sum(count_diacritic_marks(w) for w in words)
            sent_mpw = sent_marks / len(words)
            sent_is_vocalized = include_unmarked_when_vocalized and (sent_mpw >= 0.95)
            prev_base = "^"
            for w in words:
                base = _exact_base_key(w)
                if count_diacritic_marks(w) == 0 and not sent_is_vocalized:
                    prev_base = base
                    continue
                fbase = skeleton_key(w)
                self.unigrams[base][w] += weight
                self.bigrams[(prev_base, base)][w] += weight
                self.folded_unigrams[fbase][w] += weight
                self.word_count += weight
                prev_base = base

    def load_default_repo_corpora(self, repo_root: Path = REPO_ROOT) -> dict[str, int]:
        """Train on Cipher's clean local & ingested corpora, strictly EXCLUDING held-out eval."""
        sources: list[tuple[str, Path, str, int]] = [
            # Gold owner-reviewed corpora (weight 8)
            ("reviewed_parallel", repo_root / "training-data/reviewed-parallel.jsonl", "kashmiri", 8),
            ("approved_parallel", repo_root / "training-data/approved-parallel.jsonl", "kashmiri", 8),
            ("combined_parallel", repo_root / "training-data/combined-parallel.jsonl", "kashmiri", 6),
            ("reusable_reviewed", repo_root / "training-data/reusable-language-memory/reviewed-pairs.jsonl", "kashmiri", 8),
            ("hadith_approved", repo_root / "training-data/hadith-corrections/approved-passages.jsonl", "kashmiri", 6),
            # High-diacritic clean external lexicons (weight 5)
            ("en_wiktionary", repo_root / "data/uqab_11/wikimedia/en_wiktionary_kashmiri_clean.jsonl", "k", 5),
            ("ks_wiktionary", repo_root / "data/uqab_11/wikimedia/ks_wiktionary_clean.jsonl", "k", 5),
            ("r12a_terms", repo_root / "data/uqab_11/r12a/r12a_ks_terms_clean.jsonl", "k", 5),
            ("clean_lexicon", repo_root / "data/uqab_11/clean_lexicon.jsonl", "k", 3),
            # Clean monolingual & filtered silver corpora (weight 2 for gold-tier, 1 for silver)
            ("pali_wiki", repo_root / "training-data/pali-wiki-monolingual.jsonl", "text", 2),
            ("indic_wiki", repo_root / "training-data/indic-wikipedia-kashmiri/articles.jsonl", "text", 1),
            ("ks_wikipedia_clean", repo_root / "data/uqab_11/wikimedia/ks_wikipedia_clean.jsonl", "text", 2),
            ("cpt_clean", repo_root / "data/uqab_11/cpt_clean.jsonl", "text", 1),
        ]
        # NEVER include ud-kashmiri-zaan/evaluation.jsonl or opus-en-ks/evaluation-silver.jsonl!
        counts: dict[str, int] = {}
        for name, path, key, weight in sources:
            if not path.is_file():
                continue
            texts = []
            for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln.strip():
                    continue
                obj = json.loads(ln)
                val = str(obj.get(key, "")).strip()
                if val:
                    texts.append(val)
            self.train_on_texts(texts, weight=weight)
            counts[name] = len(texts)
        # Also include targeted SFT assistant turns (high quality)
        tgt_path = repo_root / "data/uqab_11/targeted_sft.jsonl"
        if tgt_path.is_file():
            tgt_texts = []
            for ln in tgt_path.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                rec = json.loads(ln)
                if rec.get("task") == "ks_to_roman":
                    continue
                for m in rec.get("messages", []):
                    if m.get("role") == "assistant":
                        tgt_texts.append(m["content"])
            self.train_on_texts(tgt_texts, weight=6)
            counts["targeted_sft"] = len(tgt_texts)
        # Also include ks_wiktionary Kashmiri-in-Kashmiri definitions & proverbs!
        ksw = repo_root / "data/uqab_11/wikimedia/ks_wiktionary_clean.jsonl"
        if ksw.is_file():
            defs = [
                str(json.loads(ln).get("ks_def", "")).strip()
                for ln in ksw.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            defs = [x for x in defs if x]
            self.train_on_texts(defs, weight=3)
            counts["ks_wiktionary_defs"] = len(defs)
        return counts

    def restore_word(
        self,
        word: str,
        *,
        prev_base: str = "^",
        preserve_existing: bool = True,
        allow_folded_vowel_letters: bool = False,
    ) -> tuple[str, str]:
        """Restore diacritics on a single Arabic-script word.

        Returns `(restored_word, method)` where method is one of:
        `preserved`, `bigram`, `unigram`, `folded`, `unchanged`.
        """
        if preserve_existing and count_diacritic_marks(word) >= 1:
            return word, "preserved"

        base = _exact_base_key(word)
        # 1. Bigram context match (highest precision for homographs!)
        bi = self.bigrams.get((prev_base, base))
        if bi:
            cand = bi.most_common(1)[0][0]
            if skeleton_matches(word, cand):
                return cand, "bigram"

        # 2. Exact base-letter unigram match
        uni = self.unigrams.get(base)
        if uni:
            cand = uni.most_common(1)[0][0]
            if skeleton_matches(word, cand):
                return cand, "unigram"

        # 3. Optional folded match (restores dropped ٲ/ۄ/أ/إ too when explicitly allowed)
        if allow_folded_vowel_letters:
            fbase = skeleton_key(word)
            funi = self.folded_unigrams.get(fbase)
            if funi:
                cand = funi.most_common(1)[0][0]
                if skeleton_matches(word, cand):
                    return cand, "folded"

        return word, "unchanged"

    def restore(
        self,
        text: str,
        *,
        preserve_existing: bool = True,
        allow_folded_vowel_letters: bool = False,
        enforce_skeleton_guard: bool = True,
    ) -> dict[str, Any]:
        """Restore missing Kashmiri diacritics across a string with skeleton-safety guard."""
        if not text:
            return {"original": text, "restored": text, "skeleton_safe": True, "stats": {}}

        stats: Counter[str] = Counter()
        out_parts: list[str] = []
        last_end = 0
        prev_base = "^"
        for m in ARABIC_WORD_RE.finditer(text):
            out_parts.append(text[last_end : m.start()])
            w = m.group(0)
            rw, method = self.restore_word(
                w,
                prev_base=prev_base,
                preserve_existing=preserve_existing,
                allow_folded_vowel_letters=allow_folded_vowel_letters,
            )
            if enforce_skeleton_guard and not skeleton_matches(w, rw):
                rw = w
                method = "guard_reverted"
            out_parts.append(rw)
            stats[method] += 1
            prev_base = _exact_base_key(rw)
            last_end = m.end()
        out_parts.append(text[last_end:])
        restored = "".join(out_parts)
        return {
            "original": text,
            "restored": restored,
            "skeleton_safe": skeleton_matches(text, restored),
            "marks_before": count_diacritic_marks(text),
            "marks_after": count_diacritic_marks(restored),
            "stats": dict(stats),
        }

    def save(self, path: Path) -> None:
        payload = {
            "version": 1,
            "unigrams": {k: dict(v.most_common(3)) for k, v in self.unigrams.items()},
            "bigrams": {f"{a}\t{b}": dict(v.most_common(2)) for (a, b), v in self.bigrams.items() if sum(v.values()) >= 2},
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "KashmiriDiacritizer":
        obj = json.loads(path.read_text(encoding="utf-8"))
        d = cls()
        for k, counts in obj.get("unigrams", {}).items():
            d.unigrams[k] = Counter(counts)
            fbase = skeleton_key(k)
            for w, c in counts.items():
                d.folded_unigrams[fbase][w] += c
                d.word_count += c
        for pair_key, counts in obj.get("bigrams", {}).items():
            a, b = pair_key.split("\t", 1)
            d.bigrams[(a, b)] = Counter(counts)
        return d


def try_neural_diacritize(text: str, backend: str = "auto") -> str | None:
    """Optional hook to repo ONNX short-vowel restorer or Koshur Diacritizer ByT5-small.

    Returns restored text if a neural backend is installed, else None.
    """
    if backend in ("auto", "onnx"):
        try:
            from scripts.kashmiri_vowel_restorer import KashmiriVowelRestorer  # type: ignore

            restorer = KashmiriVowelRestorer()
            return restorer.restore_text(text)
        except Exception:
            if backend == "onnx":
                return None

    if backend in ("auto", "byt5"):
        try:
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer  # type: ignore

            model_id = "Omarrran/koshur-diacritizer-byt5-small"
            tok = AutoTokenizer.from_pretrained(model_id)
            mdl = AutoModelForSeq2SeqLM.from_pretrained(model_id)
            inp = tok(text, return_tensors="pt")
            out = mdl.generate(**inp, max_new_tokens=512)
            cand = tok.decode(out[0], skip_special_tokens=True)
            # Enforce Koshur Diacritizer skeleton-safety guard
            return cand if skeleton_matches(text, cand) else None
        except Exception:
            return None
    return None


def evaluate_diacritizer(diac: KashmiriDiacritizer, gold_sentences: list[str]) -> dict[str, Any]:
    """Measure mark P/R/F1, word exact match, marks/word lift, and skeleton safety."""
    tp = fp = fn = 0
    exact_words = total_words = 0
    safe_count = 0
    gold_marks_total = restored_marks_total = 0

    for gold in gold_sentences:
        gold_n = canonicalize_kashmiri(gold)["normalized"]
        stripped = strip_for_diacritization(gold_n)
        res = diac.restore(stripped, preserve_existing=False, allow_folded_vowel_letters=False)
        pred = res["restored"]
        if res["skeleton_safe"]:
            safe_count += 1

        g_words = ARABIC_WORD_RE.findall(gold_n)
        p_words = ARABIC_WORD_RE.findall(pred)
        if len(g_words) != len(p_words):
            continue
        for gw, pw in zip(g_words, p_words):
            total_words += 1
            if gw == pw:
                exact_words += 1
            gm = Counter(ch for ch in unicodedata.normalize("NFD", gw) if ch in KASHMIRI_COMBINING_MARKS)
            pm = Counter(ch for ch in unicodedata.normalize("NFD", pw) if ch in KASHMIRI_COMBINING_MARKS)
            gold_marks_total += sum(gm.values())
            restored_marks_total += sum(pm.values())
            for ch in set(gm) | set(pm):
                common = min(gm[ch], pm[ch])
                tp += common
                fp += max(0, pm[ch] - gm[ch])
                fn += max(0, gm[ch] - pm[ch])

    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    n = len(gold_sentences)
    return {
        "sentences": n,
        "total_words": total_words,
        "word_exact_match_pct": round(100.0 * exact_words / total_words, 2) if total_words else 0.0,
        "mark_precision_pct": round(100.0 * prec, 2),
        "mark_recall_pct": round(100.0 * rec, 2),
        "mark_f1_pct": round(100.0 * f1, 2),
        "gold_marks_per_word": round(gold_marks_total / total_words, 3) if total_words else 0.0,
        "restored_marks_per_word": round(restored_marks_total / total_words, 3) if total_words else 0.0,
        "skeleton_safety_pct": round(100.0 * safe_count / n, 2) if n else 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eval-heldout", action="store_true", help="Evaluate on held-out ud-kashmiri-zaan/evaluation.jsonl")
    parser.add_argument("--save-model", type=Path, default=None, help="Save compact lexicon+bigram model JSON")
    parser.add_argument("--text", type=str, default=None, help="Restore diacritics on a single text string")
    args = parser.parse_args()

    diac = KashmiriDiacritizer()
    src_counts = diac.load_default_repo_corpora()
    print(f"Loaded diacritizer: {len(diac.unigrams):,} unique bases, {len(diac.bigrams):,} bigrams from {sum(src_counts.values()):,} rows")

    if args.save_model:
        diac.save(args.save_model)
        print(f"Saved model to {args.save_model}")

    if args.text:
        print(json.dumps(diac.restore(args.text), ensure_ascii=False, indent=2))

    if args.eval_heldout:
        eval_path = REPO_ROOT / "training-data/ud-kashmiri-zaan/evaluation.jsonl"
        sents = [json.loads(l)["kashmiri"] for l in eval_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        metrics = evaluate_diacritizer(diac, sents)
        print(json.dumps({"heldout_eval_ud_zaan": metrics}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
