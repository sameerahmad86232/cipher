"""Automated Kashmiri quality scoring, filtering, and deduplication.

Covers:
1. Diacritic density (`marks/word`, zero-mark rate, Kashmiri-specific mark share)
2. Script purity (Devanagari leakage, Latin/markup/URL leakage, Urdu-only chars
   and function-word drift while permitting Kashmiri aspirates `پھ/تھ/ٹھ/چھ/کھ/ژھ`)
3. OCR garbage & malformed token detection (including `server-data/lexicon.json`
   artefacts such as punctuation-only keys, placeholder defs, Wiktionary meta-text,
   comma-packed glosses, orphaned combining marks, and bad parallel length ratios)
4. Exact + skeletal + SimHash/Jaccard near-duplicate deduplication
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
import re
from typing import Any, Iterable

from .normalize import (
    KASHMIRI_COMBINING_MARKS,
    canonicalize_kashmiri,
    count_diacritic_marks,
    exact_fingerprint,
    skeletal_fingerprint,
    strip_diacritics_for_dedup,
)

# Script / token regexes
ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
ARABIC_WORD_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
OTHER_INDIC_RE = re.compile(r"[\u0980-\u0dff\U00011180-\U000111df\U00011b60-\U00011b67]")  # Bengali, Gurmukhi, Gujarati, Tamil, Sharada, etc.
CYRILLIC_CJK_RE = re.compile(r"[\u0400-\u04ff\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
LATIN_LETTER_RE = re.compile(r"[A-Za-z]")
LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)
MARKUP_OR_URL_RE = re.compile(r"(</?[A-Za-z][^>]*>|https?://|www\.|\{\{?|\}\}?)", re.IGNORECASE)

# Valid base consonants that can legitimately precede U+06BE (ھ, do-chashmi heh) in Kashmiri.
# Includes core voiceless aspirates (پھ، تھ، ٹھ، چھ، ژھ، کھ) and loan/voiced aspirates (بھ، دھ، ڈھ، جھ، گھ، رھ، ڑھ، لھ، مھ، نھ).
VALID_ASPIRATE_BASES = frozenset("پتٹچژکبدڈجگرڑلمن")

# Unambiguous Urdu/Arabic-variant chars that should not appear in canonical Kashmiri Perso-Arabic.
# Per r12a v32 (https://r12a.github.io/scripts/arab/ks):
# - ۂ (U+06C2), أ (U+0623), إ (U+0625), ؤ (U+0624) ARE valid NFC Kashmiri vowel letters!
# - ں (U+06BA) is valid word-finally in rare words like اٟں ("yeah"), so checked carefully below.
URDU_OR_NON_KS_RAW_CHARS = {
    "\u06ba": "urdu_noon_ghunna_ں",
    "\u06d3": "urdu_yeh_hamza_ۓ",
    "\u0629": "arabic_teh_marbuta_ة",
    "\u06c3": "urdu_teh_marbuta_goal_ۃ",
    "\u0653": "detached_maddah_above",
    "\u0643": "arabic_kaf_ك",
    "\u064a": "arabic_yeh_ي",
    "\u0649": "arabic_alef_maksura_ى",
}

# Characters explicitly marked "do not use" / non-Kashmiri by r12a v32.
R12A_FORBIDDEN_CHARS = {
    "\u0681": "pashto_hah_hamza_ځ",
    "\u076c": "ormuri_reh_hamza_ݬ",
    "\u08a1": "fulfulde_beh_hamza_ࢡ",
}

# Confusable / legacy / non-native characters reported as warnings (or normalized).
R12A_CONFUSABLE_CHARS = {
    "\u0673": "deprecated_alef_wavy_hamza_below_ٳ",
    "\u06c6": "non_ks_oe_ۆ",
    "\u06ce": "non_ks_yeh_small_v_ێ",
    "\u0626": "non_ks_yeh_hamza_ئ",
    "\u06ea": "non_ks_low_stop_۪",
    "\u06cd": "legacy_yeh_tail_ۍ",
    "\u065b": "legacy_inverted_v_ٛ",
}

# Rare valid Kashmiri tokens containing word-final noon ghunna ں per r12a v32.
VALID_FINAL_GHUNNA_TOKENS = frozenset({"اٟں"})

# Urdu function words / auxiliaries / postpositions rarely or never valid in pure Kashmiri prose.
# Note: matched on diacritic-stripped skeletal tokens to catch unvocalized Urdu drift too.
URDU_FUNCTION_WORDS = frozenset(
    {
        "ہے",
        "ہیں",
        "تھا",
        "تھی",
        "تھے",
        "تھیں",
        "نہیں",
        "نہيں",
        "ہوتا",
        "ہوتی",
        "ہوتے",
        "ہوگا",
        "ہوگی",
        "ہونگے",
        "ہوگئے",
        "کرنا",
        "کرتا",
        "کرتی",
        "کرتے",
        "کیونکہ",
        "انہوں",
        "انھوں",
        "تمہارا",
        "تمھارا",
        "ہمارا",
        "ہماری",
        "ہمارے",
        "ہمیں",
        "انہیں",
        "جنہیں",
        "اپنا",
        "اپنی",
        "اپنے",
        "مجھے",
        "تجھے",
        "اسے",
        "جسے",
        "اور",
        "کیوں",
        "والا",
        "والی",
        "والے",
        "ہوئے",
        "ہوئی",
        "گیا",
        "گئی",
        "گئے",
        "لیے",
        "لئے",
        "کے",
        "کی",
        "کو",
        "نے",
        "سے",
        "میں",
        "مجھ",
        "تمہارے",
        "تمہاری",
        "کونسا",
        "کونسی",
        "جیسے",
        "ویسے",
        "ایسے",
        "بہت",
        "شکریہ",  # Urdu spelling with heh (Kashmiri standard is شُکرِیا / شُکرِیہٕ)
        "آپ",
    }
)

# Notice: in skeletal form `strip_diacritics_for_dedup` maps ے -> ی, so we match
# Urdu function words directly on diacritic-stripped text *without* collapsing ے -> ی.
_COMBINING_MARK_STRIP_RE = re.compile("[" + "".join(sorted(KASHMIRI_COMBINING_MARKS)) + "\u0640]")

# Known OCR / placeholder / Wiktionary meta patterns discovered in server-data/lexicon.json
OCR_PLACEHOLDER_PATTERNS = [
    re.compile(r"english definition not supplied by the source", re.IGNORECASE),
    re.compile(r"ocr vocabulary word", re.IGNORECASE),
    re.compile(r"\b(alternative (form|spelling) of|inflection of|misspelling of|archaic form of|obsolete form of)\b", re.IGNORECASE),
    re.compile(r"\b(plural|singular|masculine|feminine|genitive|dative|ablative|ergative) of\b", re.IGNORECASE),
]

NOISE_SYMBOL_RE = re.compile(r"[|\[\]{}<>~^_=+*/\\@#$%`¦§¤]")
PUNCT_ONLY_RE = re.compile(r"^[\W_]+$", re.UNICODE)
REPEATED_CHAR_RE = re.compile(r"(.)\1{3,}")  # 4+ identical chars in a row (e.g. "....", "----", "اااا")
REPEATED_WORD_RE = re.compile(r"\b([\u0600-\u06ff]{2,})(?:\s+\1){2,}\b")  # same word 3+ times consecutively
GLUED_LATIN_DIGIT_ARABIC_RE = re.compile(r"[\u0600-\u06ff][A-Za-z0-9]|[A-Za-z0-9][\u0600-\u06ff]")
ORPHAN_MARK_RE = re.compile(r"(?:^|\s|[^\u0620-\u064a\u066e-\u06d3])[\u064b-\u065f\u0670]")
# Exclude legitimate ZWNJ / Arabic punctuation right before mark? No — a combining mark should follow a base letter.


def _strip_marks_keep_ye(text: str) -> str:
    return _COMBINING_MARK_STRIP_RE.sub("", text)


def _find_invalid_do_chashmi_heh(text: str) -> int:
    """Count standalone/word-initial/invalid `ھ` (U+06BE) not attached to an aspiratable consonant."""
    bad = 0
    for i, ch in enumerate(text):
        if ch != "\u06be":
            continue
        if i == 0:
            bad += 1
            continue
        prev = text[i - 1]
        if prev in VALID_ASPIRATE_BASES:
            continue
        # Skip combining marks if someone put a mark before ھ, inspect base
        if prev in KASHMIRI_COMBINING_MARKS and i >= 2 and text[i - 2] in VALID_ASPIRATE_BASES:
            continue
        bad += 1
    return bad


@dataclass(frozen=True)
class QualityConfig:
    """Configurable thresholds calibrated on Cipher's gold/silver Kashmiri audit."""

    min_words: int = 2
    max_words: int = 600
    min_arabic_share: float = 0.70
    gold_marks_per_word: float = 0.85
    silver_marks_per_word: float = 0.45
    cpt_marks_per_word: float = 0.30
    max_urdu_word_hits: int = 1  # >= 2 distinct/total Urdu function words triggers drift flag
    max_urdu_word_ratio: float = 0.12
    allow_raw_arabic_kaf_yeh: bool = True  # Normalizer fixes ك/ي automatically; still reported as warning
    max_length_ratio: float = 3.5  # Parallel pair src/tgt word-count ratio bound
    min_length_ratio: float = 0.28


@dataclass
class QualityResult:
    passed: bool
    score: float  # 0.0 to 1.0
    tier: str  # "gold" | "silver" | "cpt_only" | "reject"
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    normalized: str = ""


def compute_diacritic_density(text: str) -> dict[str, Any]:
    """Compute Kashmiri diacritic density (`marks/word`) and mark composition."""
    words = ARABIC_WORD_RE.findall(text)
    word_count = len(words)
    marks = count_diacritic_marks(text)
    density = (marks / word_count) if word_count else 0.0
    words_with_marks = sum(1 for w in words if count_diacritic_marks(w) > 0)
    marked_word_ratio = (words_with_marks / word_count) if word_count else 0.0
    ks_specific_chars = sum(
        1 for ch in text if ch in {"\u0672", "\u0620", "\u06cd", "\u06c4", "\u0698", "\u0654", "\u0655", "\u0656", "\u0657", "\u065a", "\u065b", "\u065f"}
    )
    return {
        "arabic_words": word_count,
        "diacritic_marks": marks,
        "marks_per_word": round(density, 4),
        "marked_word_ratio": round(marked_word_ratio, 4),
        "kashmiri_specific_count": ks_specific_chars,
    }


def detect_script_purity(raw_text: str, normalized_text: str | None = None) -> dict[str, Any]:
    """Inspect script purity, Devanagari/other-script leakage, and Urdu drift."""
    norm = canonicalize_kashmiri(raw_text)["normalized"] if normalized_text is None else normalized_text
    letters = LETTER_RE.findall(norm)
    arabic_letters = ARABIC_CHAR_RE.findall(norm)
    latin_letters = LATIN_LETTER_RE.findall(norm)
    arabic_share = (len(arabic_letters) / len(letters)) if letters else 0.0
    latin_share = (len(latin_letters) / len(letters)) if letters else 0.0

    devanagari_count = len(DEVANAGARI_RE.findall(raw_text))
    other_indic_count = len(OTHER_INDIC_RE.findall(raw_text))
    cyrillic_cjk_count = len(CYRILLIC_CJK_RE.findall(raw_text))

    # Urdu/non-canonical raw characters (before normalization fixes ك/ي/ۓ)
    raw_char_flags: dict[str, int] = {}
    for ch, label in URDU_OR_NON_KS_RAW_CHARS.items():
        hay = norm if ch == "\u0653" else raw_text
        cnt = hay.count(ch)
        if cnt:
            raw_char_flags[label] = cnt

    # Subtract rare valid Kashmiri tokens with word-final ں (e.g., اٟں "yeah" per r12a v32)
    if raw_char_flags.get("urdu_noon_ghunna_ں", 0):
        valid_ghunna = sum(1 for tok in raw_text.split() if tok.strip("،۔؟!.,:") in VALID_FINAL_GHUNNA_TOKENS)
        if valid_ghunna:
            remaining = max(0, raw_char_flags["urdu_noon_ghunna_ں"] - valid_ghunna)
            if remaining == 0:
                del raw_char_flags["urdu_noon_ghunna_ں"]
            else:
                raw_char_flags["urdu_noon_ghunna_ں"] = remaining

    r12a_forbidden_flags: dict[str, int] = {}
    for ch, label in R12A_FORBIDDEN_CHARS.items():
        cnt = raw_text.count(ch)
        if cnt:
            r12a_forbidden_flags[label] = cnt

    r12a_confusable_flags: dict[str, int] = {}
    for ch, label in R12A_CONFUSABLE_CHARS.items():
        cnt = raw_text.count(ch)
        if cnt:
            r12a_confusable_flags[label] = cnt

    # Invalid/standalone do-chashmi heh (valid Kashmiri aspirates are allowed!)
    bad_heh_count = _find_invalid_do_chashmi_heh(norm)
    if bad_heh_count:
        raw_char_flags["invalid_standalone_ھ"] = bad_heh_count

    # Urdu function-word hits on diacritic-stripped tokens (preserving `ے`)
    # Distinguish vocalized Kashmiri emphatic negation `نَے` (fatha on noon) from bare Urdu `نے`.
    raw_urdu_tokens = re.findall(r"[\u0600-\u06ff]+", norm)
    urdu_hits: list[str] = []
    for raw_tok in raw_urdu_tokens:
        if raw_tok == "ن\u064eے":
            continue
        bare = _strip_marks_keep_ye(raw_tok)
        if bare in URDU_FUNCTION_WORDS:
            urdu_hits.append(bare)
    urdu_ratio = (len(urdu_hits) / len(raw_urdu_tokens)) if raw_urdu_tokens else 0.0

    # Hard Urdu/non-native chars (noon ghunna ں excluding اٟں, teh marbuta ة/ۃ, detached combining maddah ٓ)
    hard_urdu_chars = (
        raw_char_flags.get("urdu_noon_ghunna_ں", 0)
        + raw_char_flags.get("arabic_teh_marbuta_ة", 0)
        + raw_char_flags.get("urdu_teh_marbuta_goal_ۃ", 0)
        + raw_char_flags.get("detached_maddah_above", 0)
    )

    return {
        "arabic_share": round(arabic_share, 4),
        "latin_share": round(latin_share, 4),
        "devanagari_count": devanagari_count,
        "other_indic_count": other_indic_count,
        "cyrillic_cjk_count": cyrillic_cjk_count,
        "raw_char_flags": raw_char_flags,
        "r12a_forbidden_flags": r12a_forbidden_flags,
        "r12a_confusable_flags": r12a_confusable_flags,
        "hard_urdu_char_count": hard_urdu_chars,
        "bad_do_chashmi_heh": bad_heh_count,
        "urdu_function_word_hits": urdu_hits,
        "urdu_word_count": len(urdu_hits),
        "urdu_word_ratio": round(urdu_ratio, 4),
    }


def detect_ocr_garbage(text: str) -> dict[str, Any]:
    """Detect OCR artefacts, malformed tokens, and non-linguistic garbage."""
    stripped = text.strip()
    flags: list[str] = []
    if not stripped:
        return {"is_garbage": True, "flags": ["empty_text"], "symbol_ratio": 0.0}

    if PUNCT_ONLY_RE.match(stripped):
        flags.append("punctuation_only")
    if MARKUP_OR_URL_RE.search(stripped):
        flags.append("markup_or_url")
    if REPEATED_CHAR_RE.search(stripped):
        flags.append("repeated_char_run")
    if REPEATED_WORD_RE.search(stripped):
        flags.append("repeated_word_loop")
    if GLUED_LATIN_DIGIT_ARABIC_RE.search(stripped):
        flags.append("glued_script_or_digit_in_word")
    if ORPHAN_MARK_RE.search(stripped):
        flags.append("orphaned_combining_mark")
    if "\ufffd" in stripped:
        flags.append("replacement_char_ufffd")

    # Allow standard scholarly/literary omission ellipses `[...]` or `[…]`
    # while still catching Wiki/code brackets, `%s`/`$1` templates, `==`, etc.
    for_noise = re.sub(r"\[\s*(?:\.\.\.|…)\s*\]", "…", stripped)
    noise_syms = len(NOISE_SYMBOL_RE.findall(for_noise))
    non_space = len(re.sub(r"\s+", "", for_noise))
    symbol_ratio = (noise_syms / non_space) if non_space else 0.0
    if noise_syms >= 2 or symbol_ratio > 0.05:
        flags.append("excess_noise_symbols")

    for pat in OCR_PLACEHOLDER_PATTERNS:
        if pat.search(stripped):
            flags.append("placeholder_or_meta_text")
            break

    # Very long unbroken token (likely OCR glued line)
    if any(len(tok) > 45 for tok in stripped.split() if not tok.startswith("http")):
        flags.append("oversized_glued_token")

    return {
        "is_garbage": bool(flags),
        "flags": flags,
        "symbol_ratio": round(symbol_ratio, 4),
    }


def assess_kashmiri_text(
    raw_text: str,
    config: QualityConfig = QualityConfig(),
) -> QualityResult:
    """Evaluate a Kashmiri Perso-Arabic text string and assign a quality tier."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return QualityResult(passed=False, score=0.0, tier="reject", reasons=["empty_text"])

    norm_res = canonicalize_kashmiri(raw_text)
    norm = norm_res["normalized"]
    warnings = list(norm_res["warnings"])
    reasons: list[str] = []

    purity = detect_script_purity(raw_text, normalized_text=norm)
    density = compute_diacritic_density(norm)
    ocr = detect_ocr_garbage(norm)

    words = norm.split()
    word_count = len(words)

    # Hard length checks
    if word_count < config.min_words:
        reasons.append("too_short")
    if word_count > config.max_words:
        reasons.append("too_long")

    # Script leakage checks
    if purity["devanagari_count"] > 0:
        reasons.append("devanagari_leakage")
    if purity["other_indic_count"] > 0:
        reasons.append("other_indic_leakage")
    if purity["cyrillic_cjk_count"] > 0:
        reasons.append("foreign_script_leakage")
    if purity["r12a_forbidden_flags"]:
        reasons.append("r12a_forbidden_chars")
    if purity["arabic_share"] < config.min_arabic_share:
        reasons.append("low_arabic_script_share")

    # Urdu drift checks
    if purity["hard_urdu_char_count"] > 0:
        reasons.append("urdu_specific_chars")
    if purity["bad_do_chashmi_heh"] > 0:
        warnings.append(f"invalid_standalone_ھ:{purity['bad_do_chashmi_heh']}")
        if purity["bad_do_chashmi_heh"] >= 2:
            reasons.append("invalid_do_chashmi_heh")
    if (
        purity["urdu_word_count"] > config.max_urdu_word_hits
        or (purity["urdu_word_count"] >= 1 and purity["urdu_word_ratio"] > config.max_urdu_word_ratio)
    ):
        reasons.append("urdu_function_word_drift")
    elif purity["urdu_word_count"] == 1:
        warnings.append(f"possible_urdu_word:{purity['urdu_function_word_hits'][0]}")

    # Soft warning for raw Arabic kaf/yeh/ۓ normalized away
    for lbl in ("arabic_kaf_ك", "arabic_yeh_ي", "arabic_alef_maksura_ى", "urdu_yeh_hamza_ۓ"):
        if lbl in purity["raw_char_flags"]:
            warnings.append(f"normalized_{lbl}:{purity['raw_char_flags'][lbl]}")

    # OCR garbage checks
    hard_ocr_flags = {
        "empty_text",
        "punctuation_only",
        "markup_or_url",
        "repeated_char_run",
        "repeated_word_loop",
        "replacement_char_ufffd",
        "excess_noise_symbols",
        "placeholder_or_meta_text",
        "oversized_glued_token",
    }
    for flag in ocr["flags"]:
        if flag in hard_ocr_flags:
            reasons.append(f"ocr_{flag}")
        else:
            warnings.append(f"ocr_{flag}")

    # Diacritic density tiering
    mpw = density["marks_per_word"]
    if mpw == 0.0:
        reasons.append("zero_diacritics")
    elif mpw < config.cpt_marks_per_word:
        reasons.append("severe_missing_diacritics")
    elif mpw < config.silver_marks_per_word:
        warnings.append("low_diacritics_cpt_only")

    # Composite quality score (0..1)
    score = 1.0
    score -= min(0.45, max(0.0, (config.gold_marks_per_word - mpw) * 0.45))
    score -= min(0.35, max(0.0, (1.0 - purity["arabic_share"]) * 0.7))
    score -= min(0.35, purity["urdu_word_ratio"] * 1.5)
    if purity["devanagari_count"] > 0:
        score -= 0.5
    if purity["hard_urdu_char_count"] > 0:
        score -= 0.25
    if ocr["is_garbage"]:
        score -= 0.35
    score -= 0.03 * len(warnings)
    score = round(max(0.0, min(1.0, score)), 4)

    # Tier assignment
    unique_reasons = list(dict.fromkeys(reasons))
    if not unique_reasons:
        if mpw >= config.gold_marks_per_word and not warnings:
            tier = "gold"
        elif mpw >= config.silver_marks_per_word:
            tier = "silver"
        else:
            tier = "cpt_only"
        passed = tier in ("gold", "silver")
    else:
        # Allow low-diacritic-only texts into cpt_only? No: keep explicit reject for SFT,
        # caller can inspect `tier` for CPT routing.
        only_low_diacritic = set(unique_reasons) == {"severe_missing_diacritics"} and mpw >= 0.20
        tier = "cpt_only" if only_low_diacritic else "reject"
        passed = False

    metrics = {
        **density,
        **purity,
        "symbol_ratio": ocr["symbol_ratio"],
        "ocr_flags": ocr["flags"],
        "word_count": word_count,
        "changed_by_normalizer": norm_res["changed"],
    }
    return QualityResult(
        passed=passed,
        score=score,
        tier=tier,
        reasons=unique_reasons,
        warnings=list(dict.fromkeys(warnings)),
        metrics=metrics,
        normalized=norm,
    )


def assess_parallel_pair(
    source_text: str,
    kashmiri_text: str,
    config: QualityConfig = QualityConfig(),
) -> QualityResult:
    """Assess an English/Hindi -> Kashmiri Perso-Arabic parallel pair."""
    src = (source_text or "").strip()
    if not src:
        return QualityResult(passed=False, score=0.0, tier="reject", reasons=["empty_source"])

    ks_res = assess_kashmiri_text(kashmiri_text, config=config)
    reasons = list(ks_res.reasons)
    warnings = list(ks_res.warnings)

    if src.casefold() == ks_res.normalized.casefold():
        reasons.append("identical_source_and_target")

    src_ocr = detect_ocr_garbage(src)
    if "placeholder_or_meta_text" in src_ocr["flags"]:
        reasons.append("source_placeholder_or_meta_text")
    if "markup_or_url" in src_ocr["flags"]:
        reasons.append("source_markup_or_url")

    # Alignment length ratio check (catches truncated CoRIL pairs)
    src_words = len(src.split())
    tgt_words = ks_res.metrics.get("word_count", 0)
    ratio = (tgt_words / src_words) if src_words else 0.0
    if src_words >= 5 and tgt_words >= 1:
        if ratio < config.min_length_ratio:
            reasons.append("truncated_target_length_ratio")
        elif ratio > config.max_length_ratio:
            reasons.append("bloated_target_length_ratio")

    unique_reasons = list(dict.fromkeys(reasons))
    metrics = {**ks_res.metrics, "source_word_count": src_words, "length_ratio": round(ratio, 3)}
    passed = not unique_reasons and ks_res.tier in ("gold", "silver")
    tier = ks_res.tier if not unique_reasons else "reject"
    score = ks_res.score if not unique_reasons else round(min(ks_res.score, 0.45), 4)
    return QualityResult(
        passed=passed,
        score=score,
        tier=tier,
        reasons=unique_reasons,
        warnings=list(dict.fromkeys(warnings)),
        metrics=metrics,
        normalized=ks_res.normalized,
    )


def assess_lexicon_entry(
    entry: dict[str, Any],
    *,
    require_diacritics: bool = True,
) -> QualityResult:
    """Specialized checker for dictionary/lexicon entries (e.g., `server-data/lexicon.json`)."""
    k_raw = str(entry.get("k", "") or "")
    e_raw = str(entry.get("e", "") or "")
    reasons: list[str] = []
    warnings: list[str] = []

    if not k_raw.strip():
        return QualityResult(passed=False, score=0.0, tier="reject", reasons=["empty_kashmiri_key"])
    if not e_raw.strip():
        reasons.append("empty_english_gloss")

    # Check placeholders & Wiktionary meta-text in English definition
    for pat in OCR_PLACEHOLDER_PATTERNS:
        if pat.search(e_raw):
            reasons.append("placeholder_or_meta_definition")
            break
    if ARABIC_CHAR_RE.search(e_raw):
        reasons.append("arabic_in_english_gloss")
    if len(e_raw.split()) > 12:
        warnings.append("long_definition_gloss")

    # Comma-packed multi-gloss Kashmiri headword
    if "،" in k_raw or "," in k_raw:
        reasons.append("comma_packed_headword")
    if "/" in k_raw:
        warnings.append("slash_variant_headword")

    cfg = QualityConfig(
        min_words=1,
        max_words=6,
        min_arabic_share=0.85,
        gold_marks_per_word=0.75,
        silver_marks_per_word=0.35 if require_diacritics else 0.0,
        cpt_marks_per_word=0.01 if require_diacritics else 0.0,
    )
    k_res = assess_kashmiri_text(k_raw, config=cfg)
    for r in k_res.reasons:
        if not require_diacritics and r in ("zero_diacritics", "severe_missing_diacritics"):
            warnings.append(r)
        else:
            reasons.append(r)
    warnings.extend(k_res.warnings)

    unique_reasons = list(dict.fromkeys(reasons))
    passed = not unique_reasons
    tier = "gold" if (passed and k_res.metrics.get("marks_per_word", 0) >= 0.75) else ("silver" if passed else "reject")
    score = k_res.score if passed else round(min(k_res.score, 0.4), 4)
    return QualityResult(
        passed=passed,
        score=score,
        tier=tier,
        reasons=unique_reasons,
        warnings=list(dict.fromkeys(warnings)),
        metrics=k_res.metrics,
        normalized=k_res.normalized,
    )


def assess_sft_record(
    record: dict[str, Any],
    config: QualityConfig = QualityConfig(),
) -> QualityResult:
    """Assess an SFT chat record (`messages: [{role, content}, ...]`) on its assistant Kashmiri turns."""
    messages = record.get("messages", [])
    if not isinstance(messages, list) or not messages:
        return QualityResult(passed=False, score=0.0, tier="reject", reasons=["missing_messages"])

    task = str(record.get("task", ""))
    # Skip Kashmiri-script purity check for tasks whose target is intentionally English or Roman.
    if task in ("ks_to_en", "en_assistant_replay", "ks_to_roman", "roman_reply"):
        assistant_texts = [m.get("content", "") for m in messages if m.get("role") == "assistant"]
        ok = all(bool(t.strip()) for t in assistant_texts)
        return QualityResult(
            passed=ok,
            score=1.0 if ok else 0.0,
            tier="silver" if ok else "reject",
            reasons=[] if ok else ["empty_assistant_turn"],
            metrics={"task": task, "assistant_turns": len(assistant_texts)},
        )

    all_assistant = " ".join(
        str(m.get("content", "")) for m in messages if m.get("role") == "assistant"
    ).strip()
    return assess_kashmiri_text(all_assistant, config=config)


# ---------------------------------------------------------------------------
# Deduplication (Exact + Skeletal + 64-bit SimHash / Token Jaccard)
# ---------------------------------------------------------------------------


def _char_ngrams(text: str, n: int = 4) -> list[str]:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= n:
        return [compact] if compact else []
    return [compact[i : i + n] for i in range(len(compact) - n + 1)]


def _simhash64_from_skel(skel: str, ngram_n: int = 4) -> int:
    """Fast deterministic 64-bit SimHash over precomputed diacritic-stripped text."""
    grams = _char_ngrams(skel, n=ngram_n)
    if not grams:
        return 0
    if len(grams) > 48:
        step = max(1, len(grams) // 48)
        grams = grams[::step][:48]
    weights = [0] * 64
    blake2b = hashlib.blake2b
    for gram in grams:
        h = int.from_bytes(blake2b(gram.encode("utf-8"), digest_size=8).digest(), "big")
        for bit in range(64):
            weights[bit] += 1 if ((h >> bit) & 1) else -1
    out = 0
    for bit, w in enumerate(weights):
        if w > 0:
            out |= 1 << bit
    return out


def simhash64(text: str, ngram_n: int = 4) -> int:
    """Compute a deterministic 64-bit SimHash over diacritic-stripped character n-grams."""
    return _simhash64_from_skel(strip_diacritics_for_dedup(text), ngram_n=ngram_n)


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _token_jaccard(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a or not tokens_b:
        return 0.0
    inter = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    return inter / union if union else 0.0


class Deduplicator:
    """Exact + skeletal + banded SimHash near-duplicate detector.

    Uses 4 bands of 16 bits each plus 3-token shingle anchor buckets (capped at
    128 entries to prevent O(n^2) fan-out on boilerplate prefixes) and confirms
    candidates with Hamming distance and token Jaccard similarity.
    """

    _MAX_BUCKET_SIZE = 128

    def __init__(
        self,
        *,
        max_hamming: int = 6,
        min_jaccard: float = 0.85,
        min_tokens_for_near_dup: int = 4,
    ) -> None:
        self.max_hamming = max_hamming
        self.min_jaccard = min_jaccard
        self.min_tokens_for_near_dup = min_tokens_for_near_dup
        self.exact_seen: set[str] = set()
        self.skel_seen: set[str] = set()
        self._bands: list[dict[int, list[int]]] = [defaultdict(list) for _ in range(4)]
        self._anchors: dict[str, list[int]] = defaultdict(list)
        self._items: list[tuple[int, set[str]]] = []

    def _band_keys(self, h: int) -> list[int]:
        return [(h >> (16 * i)) & 0xFFFF for i in range(4)]

    def _anchor_keys(self, ordered_tokens: list[str]) -> list[str]:
        """Deterministic 3-token shingle anchors for short-sentence near-dup recall."""
        if len(ordered_tokens) < 3:
            return []
        anchors = {f"p:{' '.join(ordered_tokens[:3])}", f"s:{' '.join(ordered_tokens[-3:])}"}
        if len(ordered_tokens) >= 5:
            mid = len(ordered_tokens) // 2
            anchors.add(f"m:{' '.join(ordered_tokens[mid - 1 : mid + 2])}")
        return list(anchors)

    def _prepare(self, text: str) -> tuple[str, str, str, list[str], set[str]]:
        efp = hashlib.sha256(text.casefold().encode("utf-8")).hexdigest()[:24]
        skel = strip_diacritics_for_dedup(text)
        sfp = hashlib.sha256(skel.encode("utf-8")).hexdigest()[:24]
        ordered = skel.split()
        return efp, sfp, skel, ordered, set(ordered)

    def _find_near(self, h: int, ordered: list[str], tokens: set[str]) -> bool:
        candidates: set[int] = set()
        for band_idx, bkey in enumerate(self._band_keys(h)):
            bucket = self._bands[band_idx].get(bkey)
            if bucket and len(bucket) <= self._MAX_BUCKET_SIZE:
                candidates.update(bucket)
        for akey in self._anchor_keys(ordered):
            bucket = self._anchors.get(akey)
            if bucket and len(bucket) <= self._MAX_BUCKET_SIZE:
                candidates.update(bucket)
        for cid in candidates:
            ch, ctoks = self._items[cid]
            if _hamming(h, ch) <= self.max_hamming and _token_jaccard(tokens, ctoks) >= self.min_jaccard:
                return True
        return False

    def check(self, text: str) -> str | None:
        """Return duplicate kind ('exact' | 'skeletal' | 'near') or None if unique."""
        efp, sfp, skel, ordered, tokens = self._prepare(text)
        if efp in self.exact_seen:
            return "exact"
        if sfp in self.skel_seen:
            return "skeletal"
        if len(tokens) >= self.min_tokens_for_near_dup:
            if self._find_near(_simhash64_from_skel(skel), ordered, tokens):
                return "near"
        return None

    def add(self, text: str) -> str | None:
        """Check and register `text`. Returns duplicate reason if already seen, else None."""
        efp, sfp, skel, ordered, tokens = self._prepare(text)
        if efp in self.exact_seen:
            return "exact"
        if sfp in self.skel_seen:
            return "skeletal"
        h: int | None = None
        if len(tokens) >= self.min_tokens_for_near_dup:
            h = _simhash64_from_skel(skel)
            if self._find_near(h, ordered, tokens):
                return "near"
        self.exact_seen.add(efp)
        self.skel_seen.add(sfp)
        if h is not None:
            idx = len(self._items)
            self._items.append((h, tokens))
            for band_idx, bkey in enumerate(self._band_keys(h)):
                bucket = self._bands[band_idx][bkey]
                if len(bucket) <= self._MAX_BUCKET_SIZE:
                    bucket.append(idx)
            for akey in self._anchor_keys(ordered):
                bucket = self._anchors[akey]
                if len(bucket) <= self._MAX_BUCKET_SIZE:
                    bucket.append(idx)
        return None

    def add_many(self, texts: Iterable[str]) -> dict[str, int]:
        counts = {"kept": 0, "exact": 0, "skeletal": 0, "near": 0}
        for t in texts:
            dup = self.add(t)
            if dup is None:
                counts["kept"] += 1
            else:
                counts[dup] += 1
        return counts
