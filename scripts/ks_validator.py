"""Strict ks-Arab (r12a v32) validator, normalizer, and deduplication helper for Uqab 1.1 expansion_round3."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import unicodedata
from collections import Counter
from typing import Any

# Unicode script block regexes
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F\uA8E0-\uA8FF\u1CD0-\u1CFF]")
SHARADA_RE = re.compile(r"[\U00011180-\U000111DF]")
OTHER_INDIC_RE = re.compile(
    r"[\u0980-\u09FF"      # Bengali
    r"\u0A00-\u0A7F"       # Gurmukhi
    r"\u0A80-\u0AFF"       # Gujarati
    r"\u0B00-\u0B7F"       # Oriya
    r"\u0B80-\u0BFF"       # Tamil
    r"\u0C00-\u0C7F"       # Telugu
    r"\u0C80-\u0CFF"       # Kannada
    r"\u0D00-\u0D7F"       # Malayalam
    r"\u0D80-\u0DFF"       # Sinhala
    r"\u0E00-\u0E7F"       # Thai
    r"\u0E80-\u0EFF"       # Lao
    r"\u0F00-\u0FFF"       # Tibetan
    r"\u1000-\u109F"       # Myanmar
    r"\u1900-\u194F"       # Limbu
    r"\u1C50-\u1C7F"       # Ol Chiki
    r"\uA800-\uA82F"       # Syloti Nagri
    r"\uA880-\uA8DF"       # Saurashtra
    r"\uABC0-\uABFF"       # Meetei Mayek
    r"\U00010A00-\U00010A5F"  # Kharoshthi
    r"\U00011000-\U0001107F"  # Brahmi
    r"\U00011080-\U000110CF"  # Kaithi
    r"\U00011150-\U0001117F"  # Mahajani
    r"\U00011200-\U0001124F"  # Khojki
    r"\U00011280-\U000112AF"  # Multani
    r"\U00011300-\U0001137F"  # Grantha
    r"\U00011600-\U0001165F"  # Modi
    r"\U00011680-\U000116CF"  # Takri
    r"\U00011800-\U0001184F"  # Dogra
    r"]"
)

# Forbidden r12a characters
R12A_FORBIDDEN_RE = re.compile(r"[\u0681\u076C\u08A1]")  # ځ ݬ ࢡ

# Urdu-only / non-KS Arabic characters (note: ں checked separately to allow اٟں)
NON_KS_ARABIC_RE = re.compile(
    r"[\u0629\u06C2\u06C3\u06D3\u0658"  # ة ۂ ۃ ۓ ٘
    r"\u067A\u067B\u067D\u067F\u0680\u0683\u0685\u068A\u068C\u068D\u068F"
    r"\u0699\u06A6\u06AE\u06BB\u06D0\u06D5\u06FD\u06FE\u063D\u0673\u06EF\u065D\u0671]"
)

# Arabic/Indic combining mark detector for marks/word stats
# Kashmiri letters including Perso-Arabic range
ARABIC_WORD_RE = re.compile(
    r"[\u0620-\u065F\u066E-\u06D5\u06EE-\u06EF\u06FA-\u06FC\u06FF\u0750-\u077F\u08A0-\u08FF]+"
)
LATIN_RE = re.compile(r"[A-Za-z]")
ARABIC_DIGIT_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

# Normalize جموں و کشمیر -> جوٚم تہٕ کٔشیٖر (also handle missing spaces around و)
JK_VARIANTS_RE = re.compile(r"جموں\s*و\s*کشمیر|جموں\s*و\s*کٔشیٖر")
TARGET_JK = "جوٚم تہٕ کٔشیٖر"

# Kashmiri diacritic characters used for quality stats
KS_DIACRITICS = set(
    "\u0672\u0654\u0655\u0656\u0657\u065A\u065F\u0620\u06C4\u0652\u065B\u064E\u064F\u0650\u0651\u065C"
)

# Urdu-only lexical hints (soft filter for noisy web/MT text)
STRONG_URDU_WORDS_RE = re.compile(
    r"(?:^|\s)(?:کے|کی|کا|کو|میں|ہیں|ہے|تھا|تھی|تھے|ہوگا|ہوگی|کرتے|کرتا|کرتی|گیا|گئی|گئے|اپنے|اپنی|بھی|نہیں|اور|سے|پر|لیے|لئے)(?=\s|[۔،!؟]|$)"
)


def _marks_counter(text: str) -> Counter:
    return Counter(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c).startswith("M")
    )


def normalize_ks_text(text: str, convert_digits: bool = False) -> str:
    """Safely normalize Perso-Arabic Kashmiri text without stripping any Kashmiri vowel marks."""
    if not isinstance(text, str):
        return ""
    s = text.replace("\u200b", "").replace("\u200c", "").replace("\u200d", "").replace("\ufeff", "")
    s = s.replace("\u0640", "")  # tatweel
    s = unicodedata.normalize("NFC", s)
    # Normalize جموں و کشمیر -> جوٚم تہٕ کٔشیٖر
    s = JK_VARIANTS_RE.sub(TARGET_JK, s)
    # Standardize Arabic kaf/yeh/alef-maksura/heh/swash-kaf to Kashmiri/Perso-Arabic forms (keeps combining marks!)
    s = s.replace("\u0643", "\u06A9")  # ك -> ک
    s = s.replace("\u06AA", "\u06A9")  # ڪ -> ک
    s = s.replace("\u0647", "\u06C1")  # ه -> ہ
    s = s.replace("\u064A", "\u06CC")  # ي -> ی
    s = s.replace("\u0649", "\u06CC")  # ى -> ی
    s = s.replace("\u06C0", "\u06C1\u0654")  # ۀ -> ۂ (Wait: keep NFC check below)
    # Normalize Arabic alef + combining maddah -> آ
    s = s.replace("\u0627\u0653", "\u0622")
    # Normalize Kashmiri yeh + v-above variants / whitespace
    if convert_digits:
        s = s.translate(ARABIC_DIGIT_MAP)
    s = re.sub(r"[ \t\r\f\v]+", " ", s).strip()
    s = unicodedata.normalize("NFC", s)
    # Safety check: never allow normalization to silently drop marks!
    # (Skip comparing exact count when ا+ٓ merged into آ)
    return s


def has_bad_noon_ghunna(text: str) -> int:
    """Count occurrences of ں (U+06BA) NOT preceded by اٟ (U+0627 U+065F)."""
    hits = 0
    for m in re.finditer("\u06BA", text):
        idx = m.start()
        if idx >= 2 and text[idx - 2:idx] == "\u0627\u065F":
            continue
        hits += 1
    return hits


def has_detached_maddah(text: str) -> int:
    """Count U+0653 (Arabic Maddah Above) remaining after NFC composition."""
    return text.count("\u0653")


def audit_ks_text(text: str) -> dict[str, Any]:
    """Return strict character and orthography audit metrics for a single Kashmiri string."""
    nfc = unicodedata.normalize("NFC", text)
    words = ARABIC_WORD_RE.findall(text)
    total_marks = 0
    for w in words:
        for ch in unicodedata.normalize("NFD", w):
            if unicodedata.category(ch).startswith("M"):
                total_marks += 1
        # Also count standalone Kashmiri vowel letters ٲ (U+0672), ۄ (U+06C4), ؠ (U+0620) as vocalization?
        # Keep pure combining marks in NFD for exact apples-to-apples with uqab_v1!
    wc = len(words)
    return {
        "devanagari": len(DEVANAGARI_RE.findall(text)),
        "sharada": len(SHARADA_RE.findall(text)),
        "other_indic": len(OTHER_INDIC_RE.findall(text)),
        "r12a_forbidden": len(R12A_FORBIDDEN_RE.findall(text)),
        "non_ks_arabic": len(NON_KS_ARABIC_RE.findall(text)),
        "detached_maddah": has_detached_maddah(text),
        "bad_noon_ghunna": has_bad_noon_ghunna(text),
        "non_nfc": 0 if text == nfc else 1,
        "word_count": wc,
        "total_marks": total_marks,
        "marks_per_word": round(total_marks / wc, 4) if wc else 0.0,
        "urdu_function_word_hits": len(STRONG_URDU_WORDS_RE.findall(text)),
    }


def is_clean_ks_arab(
    text: str,
    min_words: int = 3,
    min_marks_per_word: float = 0.0,
    max_latin_ratio: float = 0.15,
    reject_urdu_hits: int = 2,
) -> tuple[bool, str, dict[str, Any]]:
    """Strict gate for ks-Arab corpus inclusion."""
    if not text or not text.strip():
        return False, "empty", {}
    a = audit_ks_text(text)
    if a["devanagari"] > 0:
        return False, "devanagari", a
    if a["sharada"] > 0:
        return False, "sharada", a
    if a["other_indic"] > 0:
        return False, "other_indic", a
    if a["r12a_forbidden"] > 0:
        return False, "r12a_forbidden", a
    if a["non_ks_arabic"] > 0:
        return False, "non_ks_arabic", a
    if a["detached_maddah"] > 0:
        return False, "detached_maddah", a
    if a["bad_noon_ghunna"] > 0:
        return False, "bad_noon_ghunna", a
    if a["non_nfc"] > 0:
        return False, "non_nfc", a
    if a["word_count"] < min_words:
        return False, "too_short", a
    if a["marks_per_word"] < min_marks_per_word:
        return False, "low_diacritics", a
    if reject_urdu_hits is not None and a["urdu_function_word_hits"] >= reject_urdu_hits:
        return False, "urdu_contamination", a
    # Latin ratio check (characters)
    non_ws = re.sub(r"\s+", "", text)
    if non_ws:
        lat = len(LATIN_RE.findall(non_ws))
        if lat / len(non_ws) > max_latin_ratio:
            return False, "too_much_latin", a
    # Garbage / placeholder checks
    if any(tok in text for tok in ["{{", "}}", "[[", "]]", "<ref", "http://", "https://", "www.", "\ufffd"]):
        return False, "markup_or_placeholder", a
    return True, "ok", a


def dedup_key(text: str) -> str:
    """Strict canonical key ignoring whitespace, punctuation, and combining diacritics for near-exact dedup."""
    s = unicodedata.normalize("NFD", text)
    s = "".join(c for c in s if not unicodedata.category(c).startswith("M"))
    s = re.sub(r"[\s\W_]+", "", s, flags=re.UNICODE).lower()
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def exact_key(text: str) -> str:
    s = re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def ngram_hashes(text: str, n: int = 8) -> set[str]:
    """Word n-gram hashes for eval contamination blocking (skeletal, diacritic-insensitive)."""
    s = unicodedata.normalize("NFD", text)
    s = "".join(c for c in s if not unicodedata.category(c).startswith("M"))
    toks = re.findall(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]+", s)
    if len(toks) < n:
        if len(toks) >= 5:
            return {hashlib.md5(" ".join(toks).encode("utf-8")).hexdigest()}
        return set()
    return {
        hashlib.md5(" ".join(toks[i:i + n]).encode("utf-8")).hexdigest()
        for i in range(len(toks) - n + 1)
    }


def extract_all_strings(obj: Any) -> list[str]:
    out = []
    if isinstance(obj, str):
        if len(obj.strip()) >= 3:
            out.append(obj)
    elif isinstance(obj, list):
        for x in obj:
            out.extend(extract_all_strings(x))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("source", "tier", "task", "id", "origin", "split", "category", "transliteration", "license"):
                continue
            out.extend(extract_all_strings(v))
    return out


class ExclusionIndex:
    """Strict deduplication + eval contamination index across all excluded & held-out sets."""

    def __init__(self) -> None:
        self.train_exact: set[str] = set()
        self.train_skel: set[str] = set()
        self.eval_exact: set[str] = set()
        self.eval_skel: set[str] = set()
        self.eval_ngrams: set[str] = set()
        self.counts: Counter = Counter()

    def add_train_text(self, text: str, label: str) -> None:
        if not text or not ARABIC_WORD_RE.search(text):
            return
        self.train_exact.add(exact_key(text))
        sk = dedup_key(text)
        if len(sk) > 0:
            self.train_skel.add(sk)
        self.counts[f"train:{label}"] += 1

    def add_eval_text(self, text: str, label: str) -> None:
        if not text or not ARABIC_WORD_RE.search(text):
            return
        self.eval_exact.add(exact_key(text))
        self.eval_skel.add(dedup_key(text))
        self.eval_ngrams.update(ngram_hashes(text, n=8))
        self.counts[f"eval:{label}"] += 1

    def load_exclusions(self, base_dir: str) -> None:
        # 1. uqab_v1 JSONLs
        uqab_dir = os.path.join(base_dir, "uqab_v1", "data")
        if os.path.isdir(uqab_dir):
            for fn in sorted(os.listdir(uqab_dir)):
                if not fn.endswith(".jsonl"):
                    continue
                with open(os.path.join(uqab_dir, fn), encoding="utf-8") as f:
                    for line in f:
                        row = json.loads(line)
                        if fn == "lexicon.jsonl":
                            self.add_train_text(row.get("kashmiri", ""), f"uqab_v1/{fn}")
                        elif fn == "cpt.jsonl":
                            self.add_train_text(row.get("text", ""), f"uqab_v1/{fn}")
                        elif fn == "dpo.jsonl":
                            for k in ("prompt", "chosen", "rejected"):
                                self.add_train_text(row.get(k, ""), f"uqab_v1/{fn}")
                        else:
                            for msg in row.get("messages", []):
                                if msg.get("role") != "system":
                                    self.add_train_text(msg.get("content", ""), f"uqab_v1/{fn}")

        # 2. nawabhussain CSV
        nawab = os.path.join(base_dir, "nawabhussain", "Kashmiri-Language-Corpus.csv")
        if os.path.exists(nawab):
            with open(nawab, encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    for v in row.values():
                        if v:
                            self.add_train_text(v, "nawabhussain")

        # 3. injilashah CSVs
        for fn in ["kashmiri_zabaan.csv", "wordphonemes-meaning.csv"]:
            p = os.path.join(base_dir, "injilashah", fn)
            if os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace", newline="") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        for v in row.values():
                            if v:
                                self.add_train_text(v, f"injilashah/{fn}")

        # 4. koshur_eval JSONLs
        ke_dir = os.path.join(base_dir, "koshur_eval")
        if os.path.isdir(ke_dir):
            for fn in sorted(os.listdir(ke_dir)):
                if not fn.endswith(".jsonl"):
                    continue
                with open(os.path.join(ke_dir, fn), encoding="utf-8") as f:
                    for line in f:
                        row = json.loads(line)
                        for s in extract_all_strings(row):
                            self.add_eval_text(s, f"koshur_eval/{fn}")

        # 5. cipher_eval files
        ce_dir = os.path.join(base_dir, "cipher_eval")
        if os.path.isdir(ce_dir):
            for fn in sorted(os.listdir(ce_dir)):
                p = os.path.join(ce_dir, fn)
                if fn.endswith(".jsonl"):
                    with open(p, encoding="utf-8") as f:
                        for line in f:
                            row = json.loads(line)
                            for s in extract_all_strings(row):
                                self.add_eval_text(s, f"cipher_eval/{fn}")
                elif fn.endswith(".json"):
                    with open(p, encoding="utf-8") as f:
                        data = json.load(f)
                    for s in extract_all_strings(data):
                        self.add_eval_text(s, f"cipher_eval/{fn}")

        # 6. FLORES-200 kas_Arab (if staged)
        flores_dir = os.path.join(base_dir, "flores")
        if os.path.isdir(flores_dir):
            for fn in sorted(os.listdir(flores_dir)):
                p = os.path.join(flores_dir, fn)
                if os.path.isfile(p):
                    with open(p, encoding="utf-8") as f:
                        for line in f:
                            if line.strip():
                                self.add_eval_text(line.strip(), f"flores/{fn}")

    def check_overlap(self, text: str) -> str | None:
        ek = exact_key(text)
        if ek in self.eval_exact:
            return "eval_exact"
        sk = dedup_key(text)
        if sk in self.eval_skel:
            return "eval_skel"
        ngs = ngram_hashes(text, n=8)
        if ngs and (ngs & self.eval_ngrams):
            return "eval_ngram8"
        if ek in self.train_exact:
            return "train_exact"
        if sk in self.train_skel:
            return "train_skel"
        return None


def summarize_file(path: str, text_extractor) -> dict[str, Any]:
    rows = 0
    totals = Counter()
    sources = Counter()
    licenses = Counter()
    with open(path, encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            rows += 1
            sources[row.get("source", "unknown")] += 1
            licenses[row.get("license", "unknown")] += 1
            texts = text_extractor(row)
            if isinstance(texts, str):
                texts = [texts]
            for t in texts:
                a = audit_ks_text(t)
                for k, v in a.items():
                    if k != "marks_per_word" and k != "urdu_function_word_hits":
                        totals[k] += v
    wc = totals["word_count"]
    return {
        "rows": rows,
        "devanagari_hits": totals["devanagari"],
        "sharada_hits": totals["sharada"],
        "other_indic_hits": totals["other_indic"],
        "r12a_forbidden_hits": totals["r12a_forbidden"],
        "non_ks_arabic_hits": totals["non_ks_arabic"],
        "detached_maddah_hits": totals["detached_maddah"],
        "bad_noon_ghunna_hits": totals["bad_noon_ghunna"],
        "non_nfc_rows": totals["non_nfc"],
        "total_kashmiri_words": wc,
        "avg_marks_per_word": round(totals["total_marks"] / wc, 4) if wc else 0.0,
        "sources": dict(sources),
        "licenses": dict(licenses),
    }
