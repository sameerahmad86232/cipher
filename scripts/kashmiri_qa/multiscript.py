"""Multi-script Kashmiri normalizer & cross-script mapper.

Supports all four Kashmiri writing systems:
  1. **Nastaliq / Perso-Arabic** (`kas_Arab`, r12a v32 aligned)
  2. **Devanagari** (`kas_Deva`, Kashmiri-specific vowels `ॳ/ॴ/ॶ/ॷ/ऺ/ऻ/ॖ/ॗ/ऑ/ऍ`)
  3. **Sharada** (`kas_Shrd`, Unicode `U+11180–U+111DF` **+ Unicode 17.0/18.0
     Sharada Supplement `U+11B60–U+11B67` Kashmiri vowel signs**, verified against
     https://www.unicode.org/Public/18.0.0/charts/nameslist/11b60/)
  4. **Romanized social-media Kashmiri** (`kas_Latn_social`, normalizing informal
     chat spellings like `kitaaaab`, `chhu/chhus/che/chhe/chhi/chhiv`, `be/buh`,
     `toh/tuhi`, `shukria/shukriya`, `kashur/koshur`, `pyeth`, `manz`)

Design:
  - `Devanagari <-> Sharada` is a **100% lossless structural bijection** covering
    independent vowels, dependent matras (including all 8 Unicode 17.0 Sharada
    Supplement Kashmiri vowel signs), consonants, virama, anusvara, candrabindu,
    visarga, danda, and digits.
  - `Perso-Arabic <-> Devanagari` uses phonetic Kashmiri rules (vowel-explicit
    alphabet <-> abugida) + preserves Kashmiri aspirates (`پھ/تھ/ٹھ/چھ/کھ/ژھ`),
    palatalization (`ؠ`), and retroflexes (`ٹ/ڈ/ڑ`).
  - `Romanized social-media -> canonical Roman -> Perso-Arabic` uses a curated
    social-media normalizer + high-frequency Kashmiri lexical dictionary so
    informal chat phrases map cleanly to fully diacritized `kas_Arab`.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from .normalize import canonicalize_kashmiri

# ---------------------------------------------------------------------------
# 1. Exact Devanagari <-> Sharada bijection (incl. Unicode 17.0/18.0 U+11B60–U+11B67)
# ---------------------------------------------------------------------------
SHARADA_SUPPLEMENT_KASHMIRI_VOWELS: list[tuple[str, str, str]] = [
    ("\U00011b60", "\u093a", "OE (ə)"),         # 𑭠 <-> ऺ
    ("\U00011b61", "\u093b", "OOE (əː)"),       # 𑭡 <-> ऻ
    ("\U00011b62", "\u0956", "UE (ɨ)"),         # 𑭢 <-> ॖ
    ("\U00011b63", "\u0957", "UUE (ɨː)"),       # 𑭣 <-> ॗ
    ("\U00011b64", "\u0946", "SHORT E (e)"),    # 𑭤 <-> ॆ
    ("\U00011b65", "\u094a", "SHORT O (o)"),    # 𑭥 <-> ॊ
    ("\U00011b66", "\u0945", "CANDRA E"),       # 𑭦 <-> ॅ
    ("\U00011b67", "\u0949", "CANDRA O (ɔ)"),   # 𑭧 <-> ॉ
]

DEVA_TO_SHARADA_MAP: dict[str, str] = {
    # Signs
    "\u0901": "\U00011180",  # ँ -> candrabindu
    "\u0902": "\U00011181",  # ं -> anusvara
    "\u0903": "\U00011182",  # ः -> visarga
    "\u094d": "\U000111c0",  # ् -> virama
    # Independent vowels
    "\u0905": "\U00011183",  # अ
    "\u0906": "\U00011184",  # आ
    "\u0907": "\U00011185",  # इ
    "\u0908": "\U00011186",  # ई
    "\u0909": "\U00011187",  # उ
    "\u090a": "\U00011188",  # ऊ
    "\u090b": "\U00011189",  # ऋ
    "\u0960": "\U0001118a",  # ॠ
    "\u090c": "\U0001118b",  # ऌ
    "\u0961": "\U0001118c",  # ॡ
    "\u090f": "\U0001118d",  # ए
    "\u0910": "\U0001118e",  # ऐ
    "\u0913": "\U0001118f",  # ओ
    "\u0914": "\U00011190",  # औ
    # Dependent vowel signs (standard + Unicode 17.0 Sharada Supplement Kashmiri signs)
    "\u093e": "\U000111b3",  # ा
    "\u093f": "\U000111b4",  # ि
    "\u0940": "\U000111b5",  # ी
    "\u0941": "\U000111b6",  # ु
    "\u0942": "\U000111b7",  # ू
    "\u0943": "\U000111b8",  # ृ
    "\u0944": "\U000111b9",  # ॄ
    "\u0962": "\U000111ba",  # ॢ
    "\u0963": "\U000111bb",  # ॣ
    "\u0947": "\U000111bc",  # े
    "\u0948": "\U000111bd",  # ै
    "\u094b": "\U000111be",  # ो
    "\u094c": "\U000111bf",  # ौ
    # Kashmiri-specific dependent vowel signs (Unicode 17.0/18.0!)
    "\u093a": "\U00011b60",  # ऺ -> 𑭠 (OE)
    "\u093b": "\U00011b61",  # ऻ -> 𑭡 (OOE)
    "\u0956": "\U00011b62",  # ॖ -> 𑭢 (UE)
    "\u0957": "\U00011b63",  # ॗ -> 𑭣 (UUE)
    "\u0946": "\U00011b64",  # ॆ -> 𑭤 (SHORT E)
    "\u094a": "\U00011b65",  # ॊ -> 𑭥 (SHORT O)
    "\u0945": "\U00011b66",  # ॅ -> 𑭦 (CANDRA E)
    "\u0949": "\U00011b67",  # ॉ -> 𑭧 (CANDRA O)
    # Consonants (ka .. ha)
    "\u0915": "\U00011191", "\u0916": "\U00011192", "\u0917": "\U00011193", "\u0918": "\U00011194", "\u0919": "\U00011195",
    "\u091a": "\U00011196", "\u091b": "\U00011197", "\u091c": "\U00011198", "\u091d": "\U00011199", "\u091e": "\U0001119a",
    "\u091f": "\U0001119b", "\u0920": "\U0001119c", "\u0921": "\U0001119d", "\u0922": "\U0001119e", "\u0923": "\U0001119f",
    "\u0924": "\U000111a0", "\u0925": "\U000111a1", "\u0926": "\U000111a2", "\u0927": "\U000111a3", "\u0928": "\U000111a4",
    "\u092a": "\U000111a5", "\u092b": "\U000111a6", "\u092c": "\U000111a7", "\u092d": "\U000111a8", "\u092e": "\U000111a9",
    "\u092f": "\U000111aa", "\u0930": "\U000111ab", "\u0932": "\U000111ac", "\u0933": "\U000111ad", "\u0935": "\U000111ae",
    "\u0936": "\U000111af", "\u0937": "\U000111b0", "\u0938": "\U000111b1", "\u0939": "\U000111b2",
    # Kashmiri nukta & punctuation & digits
    "\u093c": "\U000111ca",  # nukta
    "\u0964": "\U000111c5",  # danda ।
    "\u0965": "\U000111c6",  # double danda ॥
    "\u0966": "\U000111d0", "\u0967": "\U000111d1", "\u0968": "\U000111d2", "\u0969": "\U000111d3", "\u096a": "\U000111d4",
    "\u096b": "\U000111d5", "\u096c": "\U000111d6", "\u096d": "\U000111d7", "\u096e": "\U000111d8", "\u096f": "\U000111d9",
}

SHARADA_TO_DEVA_MAP: dict[str, str] = {v: k for k, v in DEVA_TO_SHARADA_MAP.items()}

# Kashmiri independent vowel letters in Devanagari decomposed to base + Kashmiri matra
# when mapping to Sharada (since Sharada uses अ + 𑭠/𑭡/𑭢/𑭣 for Kashmiri-only vowels).
DEVA_KS_INDEP_TO_SHARADA: dict[str, str] = {
    "\u0973": "\U00011183\U00011b60",  # ॳ -> अ + 𑭠
    "\u0974": "\U00011183\U00011b61",  # ॴ -> अ + 𑭡
    "\u0976": "\U00011183\U00011b62",  # ॶ -> अ + 𑭢
    "\u0977": "\U00011183\U00011b63",  # ॷ -> अ + 𑭣
    "\u090e": "\U00011183\U00011b64",  # ऎ -> अ + 𑭤
    "\u0912": "\U00011183\U00011b65",  # ऒ -> अ + 𑭥
    "\u090d": "\U00011183\U00011b66",  # ऍ -> अ + 𑭦
    "\u0911": "\U00011183\U00011b67",  # ऑ -> अ + 𑭧
}
SHARADA_TO_DEVA_KS_INDEP: dict[str, str] = {v: k for k, v in DEVA_KS_INDEP_TO_SHARADA.items()}


def devanagari_to_sharada(text: str) -> str:
    """Losslessly convert Kashmiri Devanagari (incl. Kashmiri vowel signs) to Sharada (Unicode 17.0+)."""
    nfd = unicodedata.normalize("NFC", text)
    out: list[str] = []
    for ch in nfd:
        if ch in DEVA_KS_INDEP_TO_SHARADA:
            out.append(DEVA_KS_INDEP_TO_SHARADA[ch])
        else:
            out.append(DEVA_TO_SHARADA_MAP.get(ch, ch))
    return "".join(out)


def sharada_to_devanagari(text: str) -> str:
    """Losslessly convert Kashmiri Sharada (Unicode 17.0+ U+11B60–U+11B67) to Devanagari."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if i + 1 < n and text[i : i + 2] in SHARADA_TO_DEVA_KS_INDEP:
            out.append(SHARADA_TO_DEVA_KS_INDEP[text[i : i + 2]])
            i += 2
            continue
        out.append(SHARADA_TO_DEVA_MAP.get(text[i], text[i]))
        i += 1
    return unicodedata.normalize("NFC", "".join(out))


# ---------------------------------------------------------------------------
# 2. Script detection
# ---------------------------------------------------------------------------
_ARAB_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
_DEVA_RE = re.compile(r"[\u0900-\u097f]")
_SHRD_RE = re.compile(r"[\U00011180-\U000111df\U00011b60-\U00011b7f]")
_LATN_RE = re.compile(r"[A-Za-z]")


def detect_script(text: str) -> str:
    """Classify text script as `perso_arabic`, `devanagari`, `sharada`, `roman`, `mixed`, or `other`."""
    counts = {
        "perso_arabic": len(_ARAB_RE.findall(text)),
        "devanagari": len(_DEVA_RE.findall(text)),
        "sharada": len(_SHRD_RE.findall(text)),
        "roman": len(_LATN_RE.findall(text)),
    }
    total = sum(counts.values())
    if total == 0:
        return "other"
    active = [k for k, v in counts.items() if v > 0 and (v / total) >= 0.15]
    if len(active) > 1:
        return "mixed"
    return max(counts, key=counts.get)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Perso-Arabic <-> Devanagari phonetic converter (core Kashmiri mappings)
# ---------------------------------------------------------------------------
_ARAB_ASPIRATES_TO_DEVA = [
    ("پھ", "फ"), ("تھ", "थ"), ("ٹھ", "ठ"), ("چھ", "छ"), ("ژھ", "छ़"), ("کھ", "ख"),
    ("بھ", "भ"), ("دھ", "ध"), ("ڈھ", "ढ"), ("جھ", "झ"), ("گھ", "घ"),
]

_ARAB_CONS_TO_DEVA = {
    "پ": "प", "ب": "ब", "ت": "त", "ط": "त", "ٹ": "ट", "د": "द", "ڈ": "ड",
    "ک": "क", "ق": "क़", "گ": "ग", "غ": "ग़", "خ": "ख़", "ف": "फ़",
    "چ": "च", "ج": "ज", "ژ": "च़",
    "س": "स", "ث": "स", "ص": "स", "ش": "श",
    "ز": "ज़", "ذ": "ज़", "ض": "ज़", "ظ": "ज़",
    "م": "म", "ن": "न", "ر": "र", "ڑ": "ड़", "ل": "ल", "و": "व", "ہ": "ह", "ح": "ह", "ی": "य",
    "ؠ": "्य", "ۍ": "्य",
}

_ARAB_VOWEL_TO_DEVA_MATRA = {
    "\u064e": "",       # fatha -> inherent a
    "\u0650": "\u093f", # kasra -> ि
    "\u064f": "\u0941", # damma -> ु
    "\u0654": "\u093a", # hamza above (/ə/) -> ऺ
    "\u0655": "\u0956", # hamza below (/ɨ/) -> ॖ
    "\u065f": "\u0957", # wavy hamza below (/ɨː/) -> ॗ
    "\u065a": "\u0946", # small v above -> ॆ
    "\u0656": "\u0940", # subscript alef -> ी
    "\u0657": "\u0942", # inverted damma -> ू
    "\u0672": "\u093b", # ٲ -> ऻ
    "\u06c4": "\u094f", # ۄ -> ॏ (Kashmiri Wiktionary/Devanagari aw matra!)
}

_ARAB_INDEP_TO_DEVA = {
    "آ": "आ", "ٲ": "ॴ", "أ": "ॳ", "إ": "ॶ", "اَ": "अ", "اِ": "इ", "اُ": "उ",
    "اٟ": "ॷ", "ایٖ": "ई", "اوٗ": "ऊ", "ایٚ": "ऎ", "ای": "ए", "اوٚ": "ऒ", "او": "ओ", "اۄ": "ऑ",
    "ا": "आ",
}

_ARAB_MARK_SET = frozenset("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653\u0654\u0655\u0656\u0657\u065a\u065b\u065f\u0670")
_ARAB_LONG_VOWEL_LETTERS = frozenset("اٲآوۄیۓے")


def perso_arabic_to_devanagari(text: str) -> str:
    """Convert diacritized Kashmiri Perso-Arabic to Kashmiri Devanagari (`kas_Deva`)."""
    norm = canonicalize_kashmiri(text, strict_r12a=True)["normalized"]
    out: list[str] = []
    words = re.split(r"(\s+|[،؛؟۔!,.?:;()«»])", norm)
    for tok in words:
        if tok == "۔":
            out.append("।")
            continue
        if tok == "،":
            out.append(",")
            continue
        if tok == "؟":
            out.append("?")
            continue
        if not tok or not _ARAB_RE.search(tok):
            out.append(tok)
            continue
        i = 0
        n = len(tok)
        word_out: list[str] = []
        at_start = True
        prev_was_cons = False
        while i < n:
            matched_indep = False
            if at_start:
                for k, v in sorted(_ARAB_INDEP_TO_DEVA.items(), key=lambda x: -len(x[0])):
                    if tok.startswith(k, i):
                        word_out.append(v)
                        i += len(k)
                        matched_indep = True
                        at_start = False
                        prev_was_cons = False
                        break
            if matched_indep:
                continue

            ch = tok[i]

            # Ignore Perso-Arabic ZWNJ inside Devanagari words (e.g., ۂسؠ‌تِس -> हऺस्यतिस)
            if ch == "\u200c":
                i += 1
                continue

            # r12a v32 onset clusters: jazm/inverted-v (U+0652/U+065B) sits on the MEDIAL consonant (ر or ی)
            # OR immediately after its short vowel mark (e.g., کرْٔنٛڈ -> क्रऺंड, ترُٛسَتَتھ -> त्रुसतथ, نیُٛن -> न्युन).
            if prev_was_cons and ch in ("ر", "ی"):
                if i + 1 < n and tok[i + 1] in ("\u0652", "\u065b"):
                    word_out.append("\u094d")
                    word_out.append("र" if ch == "ر" else "य")
                    i += 2
                    at_start = False
                    prev_was_cons = True
                    continue
                if i + 2 < n and tok[i + 1] in _ARAB_VOWEL_TO_DEVA_MATRA and tok[i + 2] in ("\u0652", "\u065b"):
                    word_out.append("\u094d")
                    word_out.append("र" if ch == "ر" else "य")
                    word_out.append(_ARAB_VOWEL_TO_DEVA_MATRA[tok[i + 1]])
                    i += 3
                    at_start = False
                    prev_was_cons = False
                    continue

            # Aspirated digraphs
            if i + 1 < n:
                dig = tok[i : i + 2]
                asp_hit = next((dv for ak, dv in _ARAB_ASPIRATES_TO_DEVA if ak == dig), None)
                if asp_hit is not None:
                    word_out.append(asp_hit)
                    i += 2
                    at_start = False
                    prev_was_cons = True
                    continue
                if dig == "یٖ":
                    word_out.append("\u0940" if word_out else "ई")
                    i += 2
                    prev_was_cons = False
                    continue
                if dig == "وٗ":
                    word_out.append("\u0942" if word_out else "ऊ")
                    i += 2
                    prev_was_cons = False
                    continue
                if dig == "یٚ":
                    word_out.append("\u0946" if word_out else "ऎ")
                    i += 2
                    prev_was_cons = False
                    continue
                if dig == "وٚ":
                    word_out.append("\u094a" if word_out else "ऒ")
                    i += 2
                    prev_was_cons = False
                    continue
                if dig == "ےٚ":
                    word_out.append("\u0946")
                    i += 2
                    prev_was_cons = False
                    continue
                if dig in ("نْ", "نٛ"):
                    word_out.append("\u0902")
                    i += 2
                    prev_was_cons = False
                    continue
                if dig == "ہٕ" and i + 2 == n:
                    word_out.append("\u0956")
                    i += 2
                    prev_was_cons = False
                    continue
                # Word-final ہِ -> ि (e.g., تہِ -> ति, لَچہِ -> लचि)
                if dig == "ہ\u0650" and i + 2 == n:
                    word_out.append("\u093f")
                    i += 2
                    prev_was_cons = False
                    continue

            if ch == "ے":
                # After a vowel/fatha/hamza (e.g. درٕٛے, یِمَے, بَلاے, زٕے, ہِشَے) -> य, else े
                if not prev_was_cons and not at_start:
                    word_out.append("य")
                    prev_was_cons = True
                else:
                    word_out.append("\u0947")
                    prev_was_cons = False
            elif ch == "ی" and prev_was_cons and not at_start:
                nxt = tok[i + 1] if i + 1 < n else ""
                if nxt == "":
                    # r12a v32: word-final /iː/ drops subscript alef ٖ -> ी (e.g. اَرٕتٲجی -> अरॖतऻजी)
                    word_out.append("\u0940")
                    prev_was_cons = False
                elif nxt not in _ARAB_MARK_SET and nxt not in ("ا", "ٲ", "و", "ۄ"):
                    # Unmarked medial ی before a consonant -> े (e.g. سَفید -> सफ़ेद)
                    word_out.append("\u0947")
                    prev_was_cons = False
                else:
                    word_out.append("य")
                    prev_was_cons = True
            elif ch == "ا":
                word_out.append("\u093e" if not at_start else "आ")
                prev_was_cons = False
            elif ch == "ٲ":
                word_out.append("\u093b" if not at_start else "ॴ")
                prev_was_cons = False
            elif ch == "ۄ":
                word_out.append("\u094f" if not at_start else "ऑ")
                prev_was_cons = False
            elif ch == "و" and prev_was_cons and not at_start:
                nxt = tok[i + 1] if i + 1 < n else ""
                if nxt == "" or (nxt not in _ARAB_MARK_SET and nxt not in ("ا", "ٲ")):
                    word_out.append("\u094b")
                    prev_was_cons = False
                else:
                    word_out.append("व")
                    prev_was_cons = True
            elif ch == "ۂ":
                word_out.append("ह\u093a")
                prev_was_cons = False
            elif ch == "ؤ":
                word_out.append("व\u093a")
                prev_was_cons = False
            elif ch in ("\u0652", "\u065b"):  # jazm / sukun
                word_out.append("\u094d")
                prev_was_cons = False
            elif ch in _ARAB_VOWEL_TO_DEVA_MATRA:
                word_out.append(_ARAB_VOWEL_TO_DEVA_MATRA[ch])
                prev_was_cons = False
            elif ch == "ہ" and i + 2 == n and tok[i + 1] == "ہ":
                word_out.append("ह")
                i += 2
                prev_was_cons = True
                at_start = False
                continue
            elif ch == "ع":
                # Avoid leaking raw Arabic ع into Devanagari (e.g., طَمَع -> तमाह, فَرَع -> फ़राह).
                if i + 1 == n and i > 0 and tok[i - 1] == "\u064e":
                    word_out.append("\u093eह")
                else:
                    word_out.append("ह")
                prev_was_cons = True
            elif ch in _ARAB_CONS_TO_DEVA:
                if ch in ("ؠ", "ۍ") and prev_was_cons:
                    word_out.append("\u094dय")
                    prev_was_cons = False
                else:
                    word_out.append(_ARAB_CONS_TO_DEVA[ch])
                    prev_was_cons = True
            else:
                word_out.append(ch)
                prev_was_cons = False
            i += 1
            at_start = False
        out.append("".join(word_out))
    return "".join(out)


def perso_arabic_to_sharada(text: str) -> str:
    """Map Kashmiri Perso-Arabic -> Devanagari -> Sharada (incl. Unicode 17.0 Supplement)."""
    return devanagari_to_sharada(perso_arabic_to_devanagari(text))


# ---------------------------------------------------------------------------
# 4. Romanized social-media Kashmiri normalizer -> canonical Perso-Arabic
# ---------------------------------------------------------------------------
_SOCIAL_ROMAN_CANON: dict[str, str] = {
    # Pronouns & honorifics
    "be": "بہٕ", "buh": "بہٕ", "bi": "بہٕ",
    "me": "مےٚ", "mea": "مےٚ", "mye": "مےٚ",
    "tse": "ژٕ", "tsuh": "ژٕ", "ze": "ژٕ",
    "su": "سُہ", "suh": "سُہ",
    "so": "سۄ", "sa": "سۄ", "se": "سۄ",
    "aes": "اَسۍ", "asi": "اَسۍ", "as": "اَسۍ",
    "toh": "تُہۍ", "tohi": "تُہۍ", "tuhi": "تُہۍ", "tohy": "تُہۍ",
    "tuhund": "تُہُنٛد", "tuhunz": "تُہٕنٛز",
    "myon": "میون", "myani": "میٲنۍ", "myaan": "میٲنۍ",
    "soun": "سون", "soon": "سون", "saan": "سٲنۍ",
    "tam": "تٔمۍ", "tem": "تٔمۍ", "team": "تٔمۍ",
    "tim": "تِم", "timan": "تِمَن",
    "gaiie": "گٔیۍ", "gaiiie": "گٔیۍ", "gayi": "گٔیۍ", "gei": "گٔیۍ",
    # Copulas & auxiliaries
    "chhu": "چھُ", "chu": "چھُ", "chuh": "چھُ",
    "chhe": "چھےٚ", "che": "چھےٚ",
    "chhi": "چھِ", "chi": "چھِ",
    "chhus": "چھُس", "chus": "چھُس", "chuoss": "چھُس",
    "chhas": "چھَس", "chas": "چھَس",
    "chhiv": "چھِو", "chiv": "چھِو", "chhuw": "چھِو", "chhiw": "چھِو", "chiw": "چھِو",
    "os": "اوس", "oas": "اوس", "aesi": "ٲسۍ",
    # Core everyday vocabulary & greetings
    "salam": "سَلام", "asalamualikum": "اَلسَلامُ عَلَیکُم", "walaikumsalam": "وَعَلَیکُمُ السَّلام",
    "haal": "حال", "hal": "حال", "khaer": "خٲر", "khair": "خٲر",
    "shukriya": "شُکرِیا", "shukria": "شُکرِیا",
    "meharbaani": "مؠہربٲنی", "meharbani": "مؠہربٲنی",
    "kashur": "کٲشُر", "koshur": "کٲشُر", "kaeshur": "کٲشُر",
    "kashir": "کٔشیٖر", "kasheer": "کٔشیٖر",
    "kya": "کِیا", "kyaa": "کِیا", "kyaazi": "کِیازِ", "kyazi": "کِیازِ",
    "kith": "کِتھ", "paeth": "پٲٹھۍ", "paethi": "پٲٹھۍ", "path": "پٲٹھۍ",
    "theek": "ٹھیٖکھ", "theekh": "ٹھیٖکھ", "thik": "ٹھیٖکھ",
    "kitaab": "کِتاب", "kitab": "کِتاب",
    "paraan": "پَران", "paran": "پَران", "paer": "پٔر", "per": "پٔر",
    "lekhaan": "لیٚکھان", "leakhaan": "لیٚکھان", "lyokh": "لیوٚکھ", "leaokh": "لیوٚکھ",
    "gatsaan": "گَژھان", "gasan": "گَژھان", "gasaan": "گَژھان",
    "karaan": "کَران", "karan": "کَران", "karun": "کَرُن",
    "manz": "مَنٛز", "menz": "مَنٛز",
    "pyeth": "پؠٹھ", "peth": "پؠٹھ",
    "raath": "راتھ", "raat": "راتھ", "rath": "راتھ",
    "az": "اَز", "aaz": "اَز",
    "pagah": "پَگاہ", "paga": "پَگاہ",
    "subuh": "صُبح", "subhas": "صُبحَس",
    "shaam": "شام", "shaamas": "شامَس",
    "aab": "آب", "chaai": "چاے", "chae": "چاے", "kahwa": "قَہوٕ",
    "ghar": "گَرٕ", "ghare": "گَرٕ", "ghaare": "گَرٕ", "ghaaare": "گَرٕ", "school": "سکوٗل",
    "preth": "پْرَتھ", "preath": "پْرَتھ", "doh": "دۄہ", "douh": "دۄہ",
    "hamesha": "ہمیشہٕ", "hamaishe": "ہمیشہٕ", "hamaish": "ہمیشہٕ",
    "setha": "سؠٹھاہ", "sethaa": "سؠٹھاہ",
    "naav": "ناو", "nav": "ناو", "khat": "خَط", "kath": "خَط", "kaam": "کٲم",
    "zeh": "زٕ", "akh": "اَکھ", "zaban": "زَبان", "zabaan": "زَبان",
    "tah": "تہٕ", "te": "تہٕ", "na": "نہٕ", "pata": "پَتہ",
}


def normalize_social_roman(text: str) -> str:
    """Normalize informal Romanized social-media Kashmiri (collapse elongation, trim punctuation)."""
    # Collapse 3+ repeated vowels/consonants: kitaaaab -> kitaab, chhuuus -> chhus, paraaaan -> paraan
    s = re.sub(r"([aeiouAEIOU])\1{2,}", r"\1\1", text)
    s = re.sub(r"([bcdfghjklmnpqrstvwxyzBCDFGHJKLMNPQRSTVWXYZ])\1{2,}", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def roman_to_perso_arabic(text: str) -> dict[str, Any]:
    """Map Romanized social-media Kashmiri to diacritized Perso-Arabic using context-aware lexical rules."""
    cleaned = normalize_social_roman(text)
    tokens = re.findall(r"[A-Za-z']+|[^A-Za-z']+", cleaned)
    out: list[str] = []
    mapped = 0
    total_alpha = 0
    prev_key = ""
    for tok in tokens:
        if not re.match(r"^[A-Za-z']+$", tok):
            if tok == "?":
                out.append("؟")
            elif tok == ",":
                out.append("،")
            elif tok == ".":
                out.append("۔")
            else:
                out.append(tok)
            continue
        total_alpha += 1
        key = tok.casefold().replace("'", "")
        # Context-aware copula agreement: plural subject aes/aesi/tim + che/chhe -> چھِ (not feminine singular چھےٚ)
        if key in ("che", "chhe") and prev_key in ("aes", "aesi", "as", "asi", "tim", "yim"):
            out.append("چھِ")
            mapped += 1
        elif key in _SOCIAL_ROMAN_CANON:
            out.append(_SOCIAL_ROMAN_CANON[key])
            mapped += 1
        else:
            out.append(tok)
        prev_key = key
    joined = canonicalize_kashmiri("".join(out))["normalized"]
    return {
        "input": text,
        "roman_normalized": cleaned,
        "perso_arabic": joined,
        "mapped_tokens": mapped,
        "total_tokens": total_alpha,
        "coverage_pct": round(100.0 * mapped / total_alpha, 1) if total_alpha else 0.0,
    }


def normalize_any_script(text: str, *, target_script: str = "perso_arabic") -> dict[str, Any]:
    """Unified entry point normalizing Kashmiri across Perso-Arabic, Devanagari, Sharada, and Roman."""
    src_script = detect_script(text)
    if target_script == "perso_arabic":
        if src_script == "perso_arabic":
            out = canonicalize_kashmiri(text)["normalized"]
        elif src_script == "roman":
            out = roman_to_perso_arabic(text)["perso_arabic"]
        else:
            out = text
    elif target_script == "devanagari":
        if src_script == "sharada":
            out = sharada_to_devanagari(text)
        elif src_script == "perso_arabic":
            out = perso_arabic_to_devanagari(text)
        else:
            out = unicodedata.normalize("NFC", text)
    elif target_script == "sharada":
        if src_script == "devanagari":
            out = devanagari_to_sharada(text)
        elif src_script == "perso_arabic":
            out = perso_arabic_to_sharada(text)
        else:
            out = text
    elif target_script == "roman":
        out = normalize_social_roman(text)
    else:
        raise ValueError(f"Unsupported target_script: {target_script!r}")
    return {"source_script": src_script, "target_script": target_script, "input": text, "output": out}
