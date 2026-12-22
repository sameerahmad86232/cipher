"""Unicode canonicalization for standard Kashmiri Perso-Arabic script.

Design principles grounded in `assets/kashmiri-orthography.json` and the
repository's owner-reviewed gold corpora:
1. Preserve ALL Kashmiri vowel and nasalization combining marks (`َ`, `ِ`, `ُ`,
   `ٔ`, `ٕ`, `ٖ`, `ٗ`, `ٚ`, `ٛ`, `ٟ`, `ّ`, `ْ`, `ٰ`).
2. Standardize Arabic/Persian presentation variants (`ك→ک`, `ي/ى→ی`,
   presentation forms via NFKC *only* on FB50-FDFF/FE70-FEFF ranges so ASCII
   and combining sequences are never corrupted), zero-width/bidi controls,
   and punctuation spacing.
3. Canonicalize common non-standard Kashmiri sequences found in OCR and web
   text (e.g., `ٮ۪` / `پٮ۪ٹھ` -> `پؠٹھ`, `اَ` / `أ` NFC care, `ے` + `ٚ`,
   `ہ` + combining hamza above vs `ۂ`, trailing-space collapse).
4. Note carefully: Unicode NFC composes `ا` + `U+0654` (`ٔ`) into `أ` (`U+0623`)
   and `و` + `U+0654` into `ؤ` (`U+0624`) and `ی` + `U+0654` into `ئ` (`U+0626`).
   We explicitly preserve Kashmiri `ٔ` (`U+0654`) as a vowel mark during mark
   counting and guard against silently losing ANY combining mark.
5. Never touch Devanagari or Latin fields with this function; apply only to
   Kashmiri Perso-Arabic fields.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import re
import unicodedata
from typing import Any

# Combining marks used in standard Kashmiri Perso-Arabic orthography.
# Note: U+0654 (hamza above, /ə/), U+0655 (hamza below, /ɨ/), U+0656 (subscript alef, /iː/),
# U+0657 (inverted damma, /uː/), U+065A (small v above, /e, o/), U+065B (inverted small v
# above, nasalization in منٛز / تُہُنٛد), U+065F (wavy hamza below, /ɨː/).
KASHMIRI_COMBINING_MARKS = frozenset(
    {
        "\u064b",  # tanwin fathatan
        "\u064c",  # tanwin dammatan
        "\u064d",  # tanwin kasratan
        "\u064e",  # fatha / zabar
        "\u064f",  # damma / pesh
        "\u0650",  # kasra / zer
        "\u0651",  # shadda
        "\u0652",  # sukun
        "\u0653",  # madda above
        "\u0654",  # hamza above (Kashmiri /ə/)
        "\u0655",  # hamza below (Kashmiri /ɨ/)
        "\u0656",  # subscript alef (Kashmiri /iː/)
        "\u0657",  # inverted damma (Kashmiri /uː/)
        "\u065a",  # small v above (Kashmiri /e, o/)
        "\u065b",  # inverted small v above (Kashmiri nasalization ٛ)
        "\u065f",  # wavy hamza below (Kashmiri /ɨː/)
        "\u0670",  # superscript alef
    }
)

# Precomposed Kashmiri-distinctive Perso-Arabic letters.
# U+0672 ٲ (alef with wavy hamza above, /əː/)
# U+0620 ؠ (Kashmiri yeh, palatalization /ʲ/)
# U+06CD ۍ (yeh with tail, word-final palatalization)
# U+06C4 ۄ (waw with ring, /ɔ/)
# U+0698 ژ (ts /t͡s/)
# U+0679 ٹ, U+0688 ڈ, U+0691 ڑ (retroflexes — shared with Urdu, valid Kashmiri)
KASHMIRI_DISTINCTIVE_CHARS = frozenset(
    {
        "\u0672",  # ٲ
        "\u0620",  # ؠ
        "\u06cd",  # ۍ
        "\u06c4",  # ۄ
        "\u0698",  # ژ
    }
)

# Combining marks counted toward Kashmiri vowel/diacritic density.
DENSITY_MARKS = frozenset(
    {
        "\u064e",  # َ
        "\u064f",  # ُ
        "\u0650",  # ِ
        "\u0651",  # ّ
        "\u0654",  # ٔ
        "\u0655",  # ٕ
        "\u0656",  # ٖ
        "\u0657",  # ٗ
        "\u065a",  # ٚ
        "\u065b",  # ٛ
        "\u065f",  # ٟ
        "\u0670",  # ٰ
    }
)

# Precomposed letters that represent an inherent Kashmiri vowel (counted in density
# alongside combining marks so words like کٲشُر, لۄکُٹ, مےٚ, پؠٹھ, ۂسؠ are fairly scored).
# Per r12a v32 (https://r12a.github.io/scripts/arab/ks): أ (ا+ٔ), إ (ا+ٕ), ؤ (و+ٔ), ۂ (ہ+ٔ)
# are all canonically valid precomposed Kashmiri vowel letters in NFC.
VOWEL_BEARING_BASE_CHARS = frozenset(
    {
        "\u0672",  # ٲ  (/əː/)
        "\u06c4",  # ۄ  (/ɔ/)
        "\u0620",  # ؠ  (palatalization marker)
        "\u06cd",  # ۍ  (legacy yeh-with-tail; kept in default mode, mapped to ؠ in strict_r12a)
        "\u0623",  # أ  (NFC of ا + U+0654, Kashmiri /ə/)
        "\u0625",  # إ  (NFC of ا + U+0655, Kashmiri /ɨ/)
        "\u0624",  # ؤ  (NFC of و + U+0654, Kashmiri /wə/)
        "\u06c2",  # ۂ  (NFC of ہ + U+0654, Kashmiri /hə/, e.g. ۂسؠ تِنؠ)
    }
)

# Zero-width / bidi / BOM / soft-hyphen characters to strip.
# Per r12a v32, U+200C (ZWNJ) is legitimately used after syllable-coda ؠ (e.g. ۂسؠ‌تِنؠ)
# to preserve the swash form, so it is handled separately below.
CONTROL_CHARS_RE = re.compile(r"[\u00ad\u061c\u200b\u200d-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
STRAY_ZWNJ_RE = re.compile(r"(?<!\u0620)(?<!\u06cd)\u200c")

# Arabic tatweel (kashida) U+0640 — decorative elongation, remove safely.
TATWEEL_RE = re.compile(r"\u0640+")

# Arabic/Urdu presentation-form codepoint ranges (safe NFKC only inside these ranges).
PRESENTATION_FORM_RE = re.compile(r"[\ufb50-\ufdff\ufe70-\ufeff]+")

# Straightforward single-codepoint variants -> canonical Kashmiri Perso-Arabic letters.
# NOTE: Do NOT map أ/إ/ؤ/ۂ blindly (valid NFC Kashmiri vowel letters per r12a v32!).
VARIANT_MAP = str.maketrans(
    {
        "\u0643": "\u06a9",  # Arabic kaf ك -> Kashmiri keheh ک
        "\u06aa": "\u06a9",  # Swash kaf ڪ -> ک
        "\u064a": "\u06cc",  # Arabic yeh ي -> Farsi/Kashmiri yeh ی
        "\u0649": "\u06cc",  # Alef maksura ى -> ی
        "\u06d0": "\u06cc",  # Pashto yeh ې -> ی
        "\u0647": "\u06c1",  # Arabic heh ه -> heh goal ہ
        "\u06d5": "\u06c1",  # Ae ە -> ہ
        "\u06c0": "\u06c1",  # Heh with yeh above ۀ -> ہ
        "\u0673": "\u0627\u065f",  # Deprecated ٳ -> اٟ (r12a v32: U+0627 U+065F)
        "\u0671": "\u0627",  # Alef wasla ٱ -> ا
        "\u0675": "\u0627\u0654",  # High hamza alef -> أ
        "\u06c6": "\u0648\u065a",  # Kurdish/Uyghur OE ۆ (Wiktionary confusable) -> وٚ (r12a v32)
        "\u06ce": "\u06cc\u065a",  # Kurdish YEH WITH SMALL V ێ (confusable) -> یٚ (r12a v32)
    }
)

# Digit standardization tables (Eastern Arabic-Indic & Extended Arabic-Indic -> ASCII digits).
ARABIC_DIGITS_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

# Non-standard Kashmiri digraph/sequence replacements found in OCR & web text.
# NOTE: Per r12a v32, U+0652 (SUKUN/jazm) is the authoritative codepoint for onset
# medials and nasalisation (NOT U+065B). Default mode preserves BOTH U+0652 and
# legacy U+065B as written; strict_r12a=True converts U+065B -> U+0652 and U+06CD -> U+0620.
SEQUENCE_REPLACEMENTS: list[tuple[re.Pattern[str], str]] = [
    # Old dotless beh + empty-centre-low-stop encoding for Kashmiri yeh ؠ (e.g., پٮ۪ٹھ -> پؠٹھ)
    (re.compile("\u066e\u06ea"), "\u0620"),
    # Subscript-dotless OCR artefact: ٮ + combining subscript alef -> ؠ
    (re.compile("\u066e\u0656"), "\u0620"),
    # Urdu hamza-above on yeh barree ۓ used for word-final ےٚ
    (re.compile("\u06d3"), "\u06d2\u065a"),
    # Normalize double/repeated combining marks (OCR stutter like ََ or ِِ or ٛٛ)
    (re.compile(r"([\u064b-\u065f\u0670])\1+"), r"\1"),
]

# Arabic/Kashmiri letter detector for punctuation normalization.
ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")

# Canonical ordering priority for multiple combining marks on the same base letter.
# Shadda first, then jazm/sukun (r12a onset clusters e.g. کرْٕم / برَْگ), then vowels.
_MARK_ORDER = {
    "\u0651": 1,  # shadda
    "\u0653": 2,  # madda
    "\u0654": 3,  # hamza above
    "\u0655": 3,  # hamza below
    "\u065f": 3,  # wavy hamza below
    "\u064e": 4,  # fatha
    "\u064f": 4,  # damma
    "\u0650": 4,  # kasra
    "\u0656": 4,  # subscript alef
    "\u0657": 4,  # inverted damma
    "\u065a": 4,  # small v above
    "\u065b": 5,  # inverted small v above (legacy repo nasalization)
    "\u0652": 5,  # sukun / jazm (r12a canonical)
    "\u0670": 7,  # superscript alef
}

_COMBINING_RUN_RE = re.compile(r"([\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]{2,})")


def _reorder_combining_marks(text: str) -> str:
    """Deterministically order stacked combining marks without dropping any."""

    def sort_run(match: re.Match[str]) -> str:
        run = match.group(1)
        return "".join(sorted(run, key=lambda ch: (_MARK_ORDER.get(ch, 9), ord(ch))))

    return _COMBINING_RUN_RE.sub(sort_run, text)


def _normalize_presentation_forms(text: str) -> str:
    return PRESENTATION_FORM_RE.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), text)


def _normalize_arabic_punctuation(text: str) -> str:
    # Remove whitespace before Arabic/Kashmiri sentence punctuation.
    text = re.sub(r"\s+([،؛؟۔!:,;?.])", r"\1", text)
    # Ensure a space after Arabic comma/semicolon/full-stop when immediately followed by a letter.
    text = re.sub(r"([،؛؟۔])(?=[\u0600-\u06ff])", r"\1 ", text)
    # Standardize trailing period after Arabic text to Urdu/Kashmiri full stop `۔`
    if ARABIC_CHAR_RE.search(text):
        text = re.sub(r"(?<=[\u0600-\u06ff\u0620-\u06ff])\s*\.$", "۔", text)
    return text


def _mark_inventory(text: str) -> Counter[str]:
    """Count all combining marks in NFD representation (including decomposed أ/إ/آ/ؤ/ئ)."""
    return Counter(
        ch
        for ch in unicodedata.normalize("NFD", text)
        if unicodedata.category(ch).startswith("M")
    )


def count_diacritic_marks(text: str) -> int:
    """Count Kashmiri vowel/diacritic marks (combining + vowel-bearing letters like ٲ, ۄ, ؠ, ۍ).

    Inspects both raw characters (preserving `أ`/`إ` NFC forms of `أ`/`إ`) and
    combining marks so `کٲشُر`, `مےٚ`, `پٔر`, `أمِہ`, `چیٖز`, `مَنٛز` are all accurately counted.
    """
    if not text:
        return 0
    count = 0
    for ch in text:
        if ch in DENSITY_MARKS or ch in VOWEL_BEARING_BASE_CHARS:
            count += 1
    return count


def _decompose_kashmiri_hamza_alef(text: str) -> str:
    """Keep word-initial Kashmiri /ə/ and /ɨ/ consistent if represented as NFC `أ`/`إ`."""
    # Note: In Python/Unicode, NFC('ا' + '\u0654') == 'أ' (U+0623) and NFC('ا' + '\u0655') == 'إ' (U+0625).
    # We keep NFC form by default so downstream tokenizers match standard Unicode NFC corpora.
    return unicodedata.normalize("NFC", text)


def canonicalize_kashmiri(
    text: str,
    *,
    standardize_digits: bool = True,
    normalize_punctuation: bool = True,
    collapse_whitespace: bool = True,
    preserve_newline: bool = False,
    strict_r12a: bool = False,
    use_external_normalizer: bool = False,
) -> dict[str, Any]:
    """Canonicalize Kashmiri Perso-Arabic text without silently dropping vowel marks.

    When `strict_r12a=True`, additionally enforces r12a v32 code-point recommendations
    by converting legacy `U+065B` (ٛ) -> `U+0652` (ْ, jazm/sukun) and `U+06CD` (ۍ) ->
    `U+0620` (ؠ, Kashmiri yeh). Default `strict_r12a=False` preserves existing
    repo gold-corpus spellings while fixing unambiguous confusables (`ۆ→وٚ`, `ێ→یٚ`,
    `ٳ→اٟ`, `ٮ۪→ؠ`, `ك→ک`, `ي/ى→ی`, `ه→ہ`, `ۓ→ےٚ`).
    """
    if not isinstance(text, str):
        raise TypeError("canonicalize_kashmiri expects a string")

    original = text
    warnings: list[str] = []

    if use_external_normalizer:
        try:
            # Optional repo adapter using KashmiriNormalizer when installed.
            from scripts.kashmiri_normalization import normalize_kashmiri  # type: ignore

            res = normalize_kashmiri(text)
            text = res["normalized"]
            warnings.extend(res.get("warnings", []))
        except Exception:
            warnings.append("External KashmiriNormalizer unavailable; used built-in canonicalizer.")

    # Step 1: Normalize presentation forms (FB50-FDFF, FE70-FEFF) to logical letters.
    norm = _normalize_presentation_forms(text)
    # Step 2: Strip zero-width/bidi/BOM controls & decorative tatweel.
    # Preserve ZWNJ immediately after syllable-coda ؠ (or legacy ۍ) per r12a v32.
    norm = CONTROL_CHARS_RE.sub("", norm)
    norm = STRAY_ZWNJ_RE.sub("", norm)
    norm = TATWEEL_RE.sub("", norm)
    # Step 3: Normalize letter variants (incl. r12a confusables ۆ->وٚ, ێ->یٚ, ٳ->اٟ).
    norm = norm.translate(VARIANT_MAP)
    # Step 4: Fix known OCR/legacy sequences and deduplicate stuttered combining marks.
    for pattern, repl in SEQUENCE_REPLACEMENTS:
        norm = pattern.sub(repl, norm)
    # Step 4b: Optional strict r12a v32 normalization.
    if strict_r12a:
        norm = norm.replace("\u065b", "\u0652").replace("\u06cd", "\u0620")
    # Step 5: Reorder stacked combining marks deterministically.
    norm = _reorder_combining_marks(norm)
    # Step 6: Optional digit standardization.
    if standardize_digits:
        norm = norm.translate(ARABIC_DIGITS_MAP)
    # Step 7: Optional punctuation spacing & whitespace cleanup.
    if normalize_punctuation:
        norm = _normalize_arabic_punctuation(norm)
    if collapse_whitespace:
        if preserve_newline:
            norm = "\n".join(re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in norm.splitlines())
            norm = re.sub(r"\n{3,}", "\n\n", norm).strip()
        else:
            norm = re.sub(r"\s+", " ", norm).strip()
    # Step 8: NFC canonical composition.
    norm = _decompose_kashmiri_hamza_alef(norm)

    # Mark-loss guard: allow dropping *duplicate* identical marks (e.g. OCR ََ -> َ),
    # but warn if an entire distinct combining mark vanished unexpectedly.
    orig_inv = _mark_inventory(original)
    norm_inv = _mark_inventory(norm)
    missing_types = sorted(ch for ch in orig_inv if norm_inv.get(ch, 0) == 0)
    benign_missing = {"\u0654", "\u0653"}
    if strict_r12a:
        benign_missing.add("\u065b")
    unexpected_missing = [ch for ch in missing_types if ch not in benign_missing]
    if unexpected_missing:
        warnings.append(
            "Unexpected loss of combining mark(s): "
            + ", ".join(f"U+{ord(c):04X}" for c in unexpected_missing)
        )

    return {
        "original": original,
        "normalized": norm,
        "changed": norm != original,
        "warnings": warnings,
        "marks_before": count_diacritic_marks(original),
        "marks_after": count_diacritic_marks(norm),
    }


_DEDUP_STRIP_PUNCT_RE = re.compile(r"[\u060c\u061b\u061f\u066b\u066c\u06d4]+")
_DEDUP_NON_WORD_RE = re.compile(r"[^\w\u0620-\u065f\u066e-\u06d3]+", re.UNICODE)
_DEDUP_WS_RE = re.compile(r"\s+")
_DEDUP_TRANSLATE = str.maketrans(
    {
        "\u0643": "\u06a9",
        "\u06aa": "\u06a9",
        "\u064a": "\u06cc",
        "\u0649": "\u06cc",
        "\u06d0": "\u06cc",
        "\u0647": "\u06c1",
        "\u06d5": "\u06c1",
        "\u06c0": "\u06c1",
        "\u0671": "\u0627",
        "ٲ": "ا",
        "آ": "ا",
        "أ": "ا",
        "إ": "ا",
        "ۄ": "و",
        "ؠ": "ی",
        "ۍ": "ی",
        "ے": "ی",
        "ۓ": "ی",
    }
)


def strip_diacritics_for_dedup(text: str) -> str:
    """Return a lowercased, diacritic-stripped skeletal form for dedup & overlap checks.

    Never use this output as training text — strictly for fingerprinting and
    contamination/near-duplicate detection (so `مےٚ پٔر کِتاب` matches `مے پر کتاب`).
    """
    t = CONTROL_CHARS_RE.sub("", TATWEEL_RE.sub("", text))
    t = t.translate(_DEDUP_TRANSLATE)
    nfd = unicodedata.normalize("NFD", t)
    stripped = "".join(ch for ch in nfd if not unicodedata.category(ch).startswith("M"))
    stripped = stripped.translate(_DEDUP_TRANSLATE)
    stripped = _DEDUP_STRIP_PUNCT_RE.sub(" ", stripped)
    stripped = _DEDUP_NON_WORD_RE.sub(" ", stripped)
    return _DEDUP_WS_RE.sub(" ", stripped).strip().casefold()


def exact_fingerprint(text: str) -> str:
    """Exact normalized SHA-256 fingerprint (24 hex chars) compatible with prepare-koshur-llm-data.py."""
    norm = canonicalize_kashmiri(text)["normalized"].casefold()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def skeletal_fingerprint(text: str) -> str:
    """Diacritic-insensitive SHA-256 fingerprint (24 hex chars) for stricter leak blocking."""
    skel = strip_diacritics_for_dedup(text)
    return hashlib.sha256(skel.encode("utf-8")).hexdigest()[:24]
