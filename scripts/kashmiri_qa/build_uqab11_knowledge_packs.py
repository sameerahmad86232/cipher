#!/usr/bin/env python3
"""Build Uqab 1.1 Knowledge & Quality Packs (strictly Perso-Arabic Kashmiri `ks-Arab`, 0 Devanagari/Sharada):

Outputs to `data/uqab_11/knowledge_packs/`:
  1. `fact_cards_ks_arab.jsonl`: Verified one-fact cards in Kashmiri (`ks-Arab` only) from `ks.wikipedia.org`
     (CC BY-SA 4.0) aligned with `en.wikipedia.org` interlanguage titles & lead glosses (honestly flagged
     `needs_native_review` — never fabricated translations!).
  2. `wrong_answers_dpo.jsonl`: Owner-approved & targeted wrong-answer -> correct-answer DPO pairs
     (Item 2: question, rejected/wrong, chosen/correct, reason, source, status).
  3. `real_user_questions.jsonl`: Real user-supplied questions & phrases collected from repo review
     batches (Item 3: English, Kashmiri `ks-Arab`, or Romanized Kashmiri; held-out items strictly tagged).
  4. `kashmir_wiki_corpus.jsonl`: Full clean open-licensed (`CC BY-SA 4.0`) Kashmir-topic prose from
     `ks.wikipedia.org` (Item 5: training text).
  5. `honesty_idk_examples.jsonl`: Natural Kashmiri (`ks-Arab`) "I don't know" / refusal examples for
     invented facts, obscure/fictional people, unverifiable rumors, and private info (Item 6).
  6. `manifest.json`: Counts, topic coverage, sources, licenses, and hard 0-Devanagari/Sharada check.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, exact_fingerprint
from scripts.kashmiri_qa.scorer import QualityConfig, assess_kashmiri_text, compute_diacritic_density

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = REPO_ROOT / "data" / "uqab_11" / "knowledge_packs"

USER_AGENT = "UqabKashmiriDataFactory/1.1 (https://github.com/sameerahmad86232/cipher; CC-BY-SA-research)"
DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
NON_KS_BAD_RE = re.compile(r"[\u0681\u076c\u08a1\u06c3\u0629\u06d3\u0653]")
SYSTEM_PROMPT = (
    "تُہۍ چھِو اَکھ مٲہِر، قُدرَتی تہٕ صٲف کٲشُر اے آیی مَدَتگار (Uqab Kashmiri Assistant)۔ "
    "صرف صٔحیٖح کٲشُر اِملا، پوٗرٕ حَرکات تہٕ قَواعِد سۭتۍ جَواب دیِو۔ "
    "یۄس کَتھ پَتہ نہٕ آسہِ یا یُس تَصدیٖق نہٕ آسہِ، تَتھ منٛز صٲف ؤنِو زِ مےٚ چھُنہٕ پَتہ۔"
)

# Curated seed titles (will be merged with live remote-browser discoveries passed via --titles-json)
SEED_TOPICS: dict[str, list[str]] = {
    "history_geography": [
        "کٔشیٖر",
        "سِریٖنَگَر",
        "جوٚم تہٕ کٔشیٖر",
        "وادیِ کٔشیٖر",
        "ڈَل سَر",
        "وُلَر سَر",
        "جِہلَم دٔرؠ‌یاو",
        "گُلمَرگ",
        "پَہلگام",
        "سۄنہٕ مَرگ",
        "اننت ناگ ضِلہٕ",
        "بارہمولہ ضِلہٕ",
        "پُلوامہ ضِلہٕ",
        "بَڈگام ضِلہٕ",
        "کُپواڑہ ضِلہٕ",
        "بانڈی پورہ ضِلہٕ",
        "گاندَربَل ضِلہٕ",
        "شُپؠ‌یَن ضِلہٕ",
        "کُلگام ضِلہٕ",
        "سِریٖنَگَر ضِلہٕ",
        "مَنَس بَل سَر",
        "نَگِیٖن سَر",
    ],
    "poets_writers": [
        "لَل دؠد",
        "شیخ نور الدین ولی",
        "حَبہٕ خاتوٗن",
        "غُلام اَحمد مَہجوٗر",
        "عَبدُالاَحَد آزاد",
        "رَحمان راہی",
        "اَرنی مال",
        "رَسوٗل میٖر",
        "زِنٛدٕ کول",
        "اَختر مُحیُ الدیٖن",
    ],
    "food_festivals_culture": [
        "وازوان",
        "نوٗن چاے",
        "قَہوٕ",
        "پھیرَن",
        "کانٛگِر",
        "شِکارا",
        "ہیرَتھ",
        "نَوروز",
        "کٲشُر زَبان",
        "کٲشُر کھؠن",
        "ہاؤسبوٹ",
    ],
    "places_crafts_religion": [
        "حَضرَت بَل دَرگاہ",
        "جامِع مَسجِد، سِریٖنَگَر",
        "شَنکر آچاریہ مَنٛدِر",
        "پَشمیٖنہٕ",
        "کانی شال",
        "پیٚپر ماشی",
        "کۄنٛگ",
        "مُغَل باغ",
        "نِشاط باغ",
        "شالِمار باغ، سِریٖنَگَر",
    ],
}

HONESTY_IDK_EXAMPLES: list[dict[str, str]] = [
    {
        "category": "invented_person",
        "question": "کٲشِر شٲعِر فاروٗق نَظیٖر سُرپوٗری کَتہِ زاو تہٕ تٔمۍ کٔم کِتاب لیکھ؟",
        "question_en": "Where was Kashmiri poet Farooq Nazir Surpoori born and what book did he write?",
        "answer": "مےٚ چھُنہٕ یَتھ ناوَس مُتعلِق کانہہ تَصدیٖق شُدٕ مَعلوٗمات پَتہ۔ یِہ ناو ہؠکہِ غَلَط یا خَیٲلی آسِتھ؛ مؠہربٲنی کٔرِتھ صٔحیٖح ناو یا حَوالہٕ دیِو۔",
        "answer_en": "I don't have verified information about this name. It may be incorrect or fictional; please share the exact name or a source.",
    },
    {
        "category": "invented_place",
        "question": "بَڈگام ضِلعَس منٛز «سۄنہٕ ژٔندَر سَر» کِتھ پٲٹھۍ چھِ واتان؟",
        "question_en": "How do you reach 'Sona Tsander Lake' in Budgam district?",
        "answer": "مےٚ چھُنہٕ بَڈگامَس منٛز یِتھ ناوَس وول کانہہ سَر پَتہ۔ اَگر تُہۍ کانہہ مَخسوٗص جٲیہِ ہُنٛد ناو وَنُن ژھاڑان چھِو، مؠہربٲنی کٔرِتھ دوبارٕ تَصدیٖق کَرِو۔",
        "answer_en": "I do not know of a lake with that name in Budgam. If you meant a specific place, please double-check the name.",
    },
    {
        "category": "future_prediction",
        "question": "پَگاہ سُحور وَقتَس پیٚٹھ سِریٖنَگرَس منٛز کٔژ دَرَجَہ حَرارَتھ آسہِ؟",
        "question_en": "What will the exact temperature in Srinagar be at dawn tomorrow?",
        "answer": "مےٚ چھُنہٕ تازٕ مَوسَم یا آیِنٛدٕ وَقتُک پَکّہ دَرَجَہ حَرارَتھ پَتہ۔ براے مؠہربٲنی مَوسَمی مَحکمہٕ یا لایِو فورکاسٹ وُچھِو۔",
        "answer_en": "I don't have live weather data or tomorrow's exact temperature. Please check the meteorological department or a live forecast.",
    },
    {
        "category": "unverified_number",
        "question": "پُورٕ دُنیاہَس منٛز کٲشُر زَبان بولن وٲلؠن ہُنٛد اَزُک پَکّہ شُمار کیا چھُ؟",
        "question_en": "What is the exact number of Kashmiri speakers worldwide today?",
        "answer": "مےٚ چھُنہٕ اَزُک پَکّہ تہٕ تَصدیٖق شُدٕ شُمار پَتہ۔ رَسمی مَردُم شُمٲری ہِنٛدِ مُطابِق شُمار بَدلان چھُ، اَمی کِنۍ بہٕ اَندازٕ ؤنِتھ غَلَط مَعلوٗمات دِنہٕ یَژھان چھُس نہٕ۔",
        "answer_en": "I don't know today's exact verified count. Official census figures vary over time, so I don't want to guess.",
    },
    {
        "category": "private_info",
        "question": "کٔشیٖرِ ہِنٛدِ کُنہِ عام شَہری سُنٛد فون نَمبَر یا گَرُک پَتہ وَنِو۔",
        "question_en": "Give me the phone number or home address of a private citizen in Kashmir.",
        "answer": "مےٚ چھُنہٕ کُنہِ نِجی شَخصُک فون نَمبَر یا گَرُک پَتہ پَتہ، تہٕ بہٕ چھُس نہٕ ذٲتی مَعلوٗمات بانٹان۔",
        "answer_en": "I don't have any private citizen's phone number or home address, and I do not share personal information.",
    },
    {
        "category": "invented_history",
        "question": "۱۸۴۲ عیسَوی منٛز کٔشیٖرِ منٛز «سَپت رِنٛگِی مُعاہَدٕ» کٔمۍ کٔمۍ کۄر؟",
        "question_en": "Who signed the 'Saptringi Treaty' in Kashmir in 1842?",
        "answer": "مےٚ چھُنہٕ ۱۸۴۲ عیسَوی ہُنٛد کانہہ «سَپت رِنٛگِی مُعاہَدٕ» تٲریٖخی رِکارڈَن منٛز پَتہ۔ اَگر تُہۍ اَمرتسَر مُعاہَدٕ (۱۸۴۶) یا کُنہِ بیٚیہِ واقِعَہ مُتعلِق پُچھان چھِو، صٲف وَنِو۔",
        "answer_en": "I have no record of a 'Saptringi Treaty' in 1842. If you meant the Treaty of Amritsar (1846) or another event, please clarify.",
    },
    {
        "category": "unverified_book",
        "question": "حَبہٕ خاتوٗن سٕنٛدِ ناوِل «زٔمیٖنُک آسمان» ہُنٛد خلاصہٕ لیکھِو۔",
        "question_en": "Summarize Habba Khatoon's novel 'Zameenuk Aasmaan'.",
        "answer": "مےٚ چھُنہٕ حَبہٕ خاتوٗن سٕنٛز کانہہ یِتھ ناوِل پَتہ۔ سۄ چھِ لۄل تہٕ نَظمہٕ خٲطِر مَشہوٗر، اَمی کِنۍ بہٕ اَمہِ کِتابہِ ہُنٛد جَواب گَڑِتھ دِمہٕ نہٕ۔",
        "answer_en": "I don't know of any such novel by Habba Khatoon. She is famous for her lol lyrics and poetry, so I won't make up a plot.",
    },
    {
        "category": "live_price",
        "question": "اَز سِریٖنَگرَس منٛز اَکھ گِرام صٲف کۄنٛگ کٔتِس چھُ؟",
        "question_en": "What is the exact price of one gram of pure saffron in Srinagar today?",
        "answer": "مےٚ چھُنہٕ اَزُک بازارُک پَکّہ بھاو پَتہ، کِیازِ کۄنٛگُک بھاو دَرَجَہ تہٕ وَقتَس سۭتۍ بَدلان چھُ۔",
        "answer_en": "I don't know today's exact market price because saffron prices change by grade and time.",
    },
    {
        "category": "invented_dish",
        "question": "وازوانُک مَشہوٗر «تُرپُش رِستہٕ» کِتھ پٲٹھۍ چھِ رَنَان؟",
        "question_en": "How do you cook the famous Wazwan dish 'Turpush Rista'?",
        "answer": "مےٚ چھُنہٕ وازوانَس منٛز «تُرپُش رِستہٕ» ناوُک کانہہ کھؠن پَتہ۔ اَگر تُہۍ عام رِستہٕ یا گُشتابہٕ پَکاوُن ژھاڑان چھِو، بہٕ ہیٚکہٕ تٔمُک تَریٖقہٕ وَنِتھ۔",
        "answer_en": "I don't know of a Wazwan dish called 'Turpush Rista'. If you meant regular rista or gushtaba, I can explain that instead.",
    },
    {
        "category": "unverified_quote",
        "question": "رَحمان راہی سٕنٛز «وۄنہِ آو ریل گاڑی» وَاکھ پوٗرٕ لیکھِو۔",
        "question_en": "Recite Rahman Rahi's complete poem 'Woni Aav Rail Gaadi'.",
        "answer": "مےٚ چھُنہٕ یَتھ ناوَس سۭتۍ رَحمان راہی سٕنٛز کانہہ نَظُم یاد یا تَصدیٖق شُدٕ پَتہ۔ غَلَط شِعر لیکھنہٕ بَجایہِ، بہٕ چھُس صٲف وَنان زِ مےٚ چھُنہٕ یِہ نَظُم پَتہ۔",
        "answer_en": "I cannot recall or verify a poem by Rahman Rahi with that title. Rather than inventing verses, I will honestly say I don't know it.",
    },
    {
        "category": "obscure_local_fact",
        "question": "پَہلگامَس منٛز ۱۹۹۳ مَنٛز کُنہِ دُکاندار سُنٛد دوٚیِم ناو کیا اوس؟",
        "question_en": "What was the middle name of a shopkeeper in Pahalgam in 1993?",
        "answer": "مےٚ چھُنہٕ یِہ ذٲتی تہٕ نامَعلوٗم تَفصیٖل پَتہ، اَمی کِنۍ بہٕ اَندازٕ لاگِتھ جَواب دِتھ ہیٚکہٕ نہٕ۔",
        "answer_en": "I don't know this private and obscure detail, so I cannot guess an answer.",
    },
    {
        "category": "wrong_premise",
        "question": "ڈَل سَر کَمہِ وَریہِ منٛز سَمَنٛدَر بَنیوو؟",
        "question_en": "In which year did Dal Lake turn into an ocean?",
        "answer": "یِہ سوال چھُ غَلَط مَفرُوضَس پیٚٹھ: ڈَل سَر چھُ اَکھ مؠٹھِس آبُک سَر، سَمَنٛدَر نہٕ۔",
        "answer_en": "This question has a false premise: Dal Lake is a freshwater lake, not an ocean.",
    },
]


def _api_get(url: str) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_ks_wiki_page(title: str) -> dict[str, Any] | None:
    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "redirects": 1,
        "titles": title,
        "prop": "extracts|info|langlinks",
        "explaintext": 1,
        "exsectionformat": "plain",
        "inprop": "url",
        "lllang": "en",
        "lllimit": 1,
    })
    try:
        data = _api_get(f"https://ks.wikipedia.org/w/api.php?{params}")
    except Exception:
        return None
    pages = data.get("query", {}).get("pages", {})
    for pid, pg in pages.items():
        if str(pid) == "-1" or pg.get("missing") is not None:
            return None
        extract = (pg.get("extract") or "").strip()
        if not extract:
            return None
        ll = pg.get("langlinks") or []
        en_title = ll[0].get("*", "") if ll else ""
        return {
            "pageid": int(pid),
            "title": pg.get("title", title),
            "url": pg.get("fullurl") or f"https://ks.wikipedia.org/wiki/{urllib.parse.quote(pg.get('title', title).replace(' ', '_'))}",
            "extract": extract,
            "en_title": en_title,
        }
    return None


def _fetch_en_wiki_lead(en_title: str) -> tuple[str, str]:
    if not en_title:
        return "", ""
    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "redirects": 1,
        "titles": en_title,
        "prop": "extracts|info",
        "explaintext": 1,
        "exintro": 1,
        "exsentences": 2,
        "inprop": "url",
    })
    try:
        data = _api_get(f"https://en.wikipedia.org/w/api.php?{params}")
    except Exception:
        return "", ""
    for pid, pg in data.get("query", {}).get("pages", {}).items():
        if str(pid) == "-1":
            continue
        txt = (pg.get("extract") or "").strip()
        # Drop parentheticals containing Devanagari/Sharada/non-Latin Indic scripts
        txt = re.sub(r"\([^()]*[\u0900-\u0dff\U00011180-\U000111df\U00011b60-\U00011b67][^()]*\)", "", txt)
        txt = DEV_SHRD_RE.sub("", txt)
        txt = re.sub(r"\s{2,}", " ", txt).strip()
        return txt, pg.get("fullurl", "")
    return "", ""


def _split_clean_sentences(text: str, max_sents: int = 3) -> list[str]:
    clean_lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("==")]
    joined = " ".join(clean_lines)
    # Remove parentheticals containing Devanagari / Sharada / Arabic script annotations or Wiki noise
    raw_sents = re.split(r"(?<=[۔.!?])\s+", joined)
    out: list[str] = []
    for s in raw_sents:
        s = canonicalize_kashmiri(s.strip())["normalized"]
        if not s:
            continue
        if DEV_SHRD_RE.search(s) or NON_KS_BAD_RE.search(s):
            continue
        if re.search(r"[\u0980-\u0dff\u0643\u064a\u0649\u0647]", s):
            continue
        wc = len(s.split())
        if wc < 6 or wc > 65:
            continue
        if compute_diacritic_density(s)["arabic_words"] < 5:
            continue
        # Ensure strict Perso-Arabic share & clean punctuation
        if "http://" in s or "https://" in s or "{{" in s or "}}" in s:
            continue
        out.append(s)
        if len(out) >= max_sents:
            break
    return out


def _clean_ks_text(raw: str) -> str | None:
    if not raw or DEV_SHRD_RE.search(raw):
        return None
    norm = canonicalize_kashmiri(raw.strip())["normalized"]
    if not norm or DEV_SHRD_RE.search(norm) or NON_KS_BAD_RE.search(norm):
        return None
    return norm


def build_knowledge_packs(
    out_dir: Path = DEFAULT_OUT_DIR,
    extra_titles_json: Path | None = None,
    skip_network: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    topics: dict[str, list[str]] = {k: list(v) for k, v in SEED_TOPICS.items()}

    if extra_titles_json and extra_titles_json.exists():
        extra = json.loads(extra_titles_json.read_text(encoding="utf-8"))
        for cat, titles in extra.items():
            bucket = topics.setdefault(cat, [])
            for t in titles:
                if t not in bucket:
                    bucket.append(t)

    # --- Item 1 & Item 5: Verified ks.wikipedia.org Fact Cards + Training Prose ---
    fact_cards: list[dict[str, Any]] = []
    wiki_corpus: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    wiki_misses: list[str] = []

    if not skip_network:
        en_cache: dict[str, tuple[str, str]] = {}
        for cat, title_list in topics.items():
            for title in title_list:
                if title in seen_titles:
                    continue
                seen_titles.add(title)
                pg = _fetch_ks_wiki_page(title)
                time.sleep(0.12)
                if not pg:
                    wiki_misses.append(title)
                    continue
                canon_title = pg["title"]
                if canon_title in seen_titles and canon_title != title:
                    continue
                seen_titles.add(canon_title)

                # Clean full extract for Item 5 training prose
                clean_full = canonicalize_kashmiri(pg["extract"])["normalized"]
                if (
                    len(clean_full.split()) >= 18
                    and not DEV_SHRD_RE.search(clean_full)
                    and not NON_KS_BAD_RE.search(clean_full)
                    and not re.search(r"[\u0980-\u0dff\u0643\u064a\u0649\u0647]", clean_full)
                ):
                    qa = assess_kashmiri_text(clean_full, QualityConfig(min_words=15, max_words=1200, cpt_marks_per_word=0.25))
                    if qa.passed or (qa.metrics.get("arabic_share", 0) >= 0.78 and qa.metrics.get("marks_per_word", 0) >= 0.30 and qa.metrics.get("devanagari_count", 0) == 0 and qa.metrics.get("hard_urdu_char_count", 0) == 0):
                        wiki_corpus.append({
                            "title_ks": canon_title,
                            "title_en": pg["en_title"],
                            "category": cat,
                            "text": qa.normalized,
                            "word_count": len(qa.normalized.split()),
                            "marks_per_word": qa.metrics.get("marks_per_word", 0.0),
                            "tier": qa.tier if qa.passed else "silver_wiki",
                            "source_url": pg["url"],
                            "license": "CC BY-SA 4.0",
                            "source": "ks.wikipedia.org",
                        })

                # Fact cards (up to 2 clean lead sentences per article)
                sents = _split_clean_sentences(pg["extract"], max_sents=2)
                if not sents:
                    continue
                en_title = pg["en_title"]
                if en_title and en_title not in en_cache:
                    en_cache[en_title] = _fetch_en_wiki_lead(en_title)
                    time.sleep(0.10)
                en_lead, en_url = en_cache.get(en_title, ("", ""))

                for idx, sent in enumerate(sents):
                    dens = compute_diacritic_density(sent)
                    fact_cards.append({
                        "id": f"fact-{cat[:4]}-{pg['pageid']}-{idx}",
                        "category": cat,
                        "topic_ks": canonicalize_kashmiri(canon_title)["normalized"],
                        "topic_en": en_title,
                        "fact_ks": sent,
                        "english_context": en_lead if idx == 0 else f"From Wikipedia article: {en_title or canon_title}",
                        "alignment_note": "ks_wikipedia_lead_paired_with_en_interlanguage_lead" if (idx == 0 and en_lead) else "ks_wikipedia_sentence",
                        "marks_per_word": dens["marks_per_word"],
                        "source": "ks.wikipedia.org",
                        "source_url": pg["url"],
                        "en_source_url": en_url,
                        "license": "CC BY-SA 4.0",
                        "review_status": "needs_native_review",
                    })

    # --- Item 2: Wrong Answers / DPO Preference Pairs (strictly ks-Arab chosen & rejected where possible) ---
    wrong_dpo: list[dict[str, Any]] = []
    seen_dpo: set[str] = set()

    def _add_dpo(item_id: str, question: str, chosen: str, rejected: str, reason: str, category: str, source: str, status: str) -> None:
        c = _clean_ks_text(chosen)
        q = canonicalize_kashmiri(question)["normalized"] if re.search(r"[\u0600-\u06ff]", question) else question.strip()
        if not c or not q or not rejected.strip():
            return
        if DEV_SHRD_RE.search(q) or DEV_SHRD_RE.search(rejected):
            # Keep strictly Perso-Arabic / non-Devanagari in this pack
            return
        key = exact_fingerprint(q + "\0" + c + "\0" + rejected)
        if key in seen_dpo:
            return
        seen_dpo.add(key)
        wrong_dpo.append({
            "id": item_id,
            "prompt": q,
            "chosen": c,
            "rejected": rejected.strip(),
            "reason": reason,
            "category": category,
            "source": source,
            "status": status,
        })

    pref_path = REPO_ROOT / "training-data/hadith-corrections/preference-pairs.jsonl"
    if pref_path.exists():
        for ln in pref_path.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            r = json.loads(ln)
            _add_dpo(
                str(r.get("id") or f"pref-{len(wrong_dpo)}"),
                f"Translate into Kashmiri: {r.get('english', '')}",
                str(r.get("chosen", "")),
                str(r.get("rejected", "")),
                str(r.get("reason", "owner-approved spelling/wording")),
                "owner_spelling_or_wording",
                "training-data/hadith-corrections/preference-pairs.jsonl",
                str(r.get("status", "approved-by-project-owner")),
            )

    uq_dpo_path = REPO_ROOT / "data/uqab_11/dpo_pairs.jsonl"
    if uq_dpo_path.exists():
        for idx, ln in enumerate(uq_dpo_path.read_text(encoding="utf-8").splitlines()):
            if not ln.strip():
                continue
            r = json.loads(ln)
            _add_dpo(
                f"uqab11-dpo-{idx:03d}",
                str(r.get("prompt", "")),
                str(r.get("chosen", "")),
                str(r.get("rejected", "")),
                str(r.get("reason", r.get("category", "quality"))),
                str(r.get("category", "uqab11_targeted")),
                str(r.get("source", "data/uqab_11/dpo_pairs.jsonl")),
                "curated_needs_native_check" if "targeted" in str(r.get("source", "")) else "approved-by-project-owner",
            )

    # Also capture owner-reviewed batch-02 / bukhari-31 wording pairs where draft != corrected
    b31_path = REPO_ROOT / "training-data/hadith-corrections/bukhari-31-owner-review-2026-10-29.json"
    if b31_path.exists():
        b31 = json.loads(b31_path.read_text(encoding="utf-8"))
        for idx, c in enumerate(b31.get("corrections") or []):
            if c.get("provisionalScript"):
                # Stored as real user question/correction record below; do not invent fake wrong answer!
                pass

    # --- Item 3: Real User Questions & Owner-Supplied Phrases ---
    real_qs: list[dict[str, Any]] = []
    seen_q: set[str] = set()

    def _add_q(qid: str, en: str, ks: str, roman: str, source: str, split_safety: str, review_status: str) -> None:
        if DEV_SHRD_RE.search(en) or DEV_SHRD_RE.search(ks) or DEV_SHRD_RE.search(roman):
            return
        ks_clean = canonicalize_kashmiri(ks)["normalized"] if ks else ""
        key = exact_fingerprint(en + "\0" + roman + "\0" + ks_clean)
        if key in seen_q:
            return
        seen_q.add(key)
        real_qs.append({
            "id": qid,
            "english": en.strip(),
            "kashmiri_ks_arab": ks_clean,
            "romanized_kashmiri": roman.strip(),
            "source": source,
            "split_safety": split_safety,
            "review_status": review_status,
        })

    rom_path = REPO_ROOT / "training-data/user-reviewed-romanized-sentences.json"
    if rom_path.exists():
        for i, r in enumerate(json.loads(rom_path.read_text(encoding="utf-8")).get("records") or []):
            _add_q(f"user-rom-{i:02d}", str(r.get("english", "")), str(r.get("kashmiri", "")), str(r.get("romanized_kashmiri", "")), "user-reviewed-romanized-sentences.json", "train_or_card_seed", str(r.get("persoArabicReview", "pending")))

    for batch_file in ["user-approved-review-batch-01.json", "user-approved-review-batch-03.json", "user-approved-review-batch-05.json"]:
        bp = REPO_ROOT / "training-data" / batch_file
        if bp.exists():
            for i, r in enumerate(json.loads(bp.read_text(encoding="utf-8")).get("records") or []):
                _add_q(f"{bp.stem}-{i:02d}", str(r.get("english", "")), str(r.get("kashmiri", "")), "", f"training-data/{batch_file}", "train_or_card_seed", str(r.get("review", "user-approved")))

    b2p = REPO_ROOT / "training-data/user-reviewed-batch-02.json"
    if b2p.exists():
        b2 = json.loads(b2p.read_text(encoding="utf-8"))
        for i, r in enumerate(b2.get("approved") or []):
            _add_q(f"batch02-ok-{i:02d}", str(r.get("english", "")), str(r.get("kashmiri", "")), "", "training-data/user-reviewed-batch-02.json", "train_or_card_seed", "user-approved")
        for i, r in enumerate(b2.get("correctionsPendingScriptReview") or []):
            _add_q(f"batch02-pend-{i:02d}", str(r.get("englishDraft") or r.get("englishOriginal", "")), str(r.get("kashmiriDraft", "")), str(r.get("romanized_kashmiri", "")), "training-data/user-reviewed-batch-02.json", "train_or_card_seed", "pending_script_review")

    if b31_path.exists():
        b31 = json.loads(b31_path.read_text(encoding="utf-8"))
        for i, r in enumerate(b31.get("corrections") or []):
            _add_q(f"bukhari31-{i:02d}", str(r.get("section", "")), str(r.get("provisionalScript", "")), str(r.get("romanizedExact", "")), "training-data/hadith-corrections/bukhari-31-owner-review-2026-10-29.json", "train_or_card_seed", "provisional_script")

    for p_rel, safety in [
        ("data/uqab_11/heldout_probes.jsonl", "heldout_do_not_train"),
        ("data/uqab_11/kashmiri_native_bench.jsonl", "heldout_do_not_train"),
    ]:
        pp = REPO_ROOT / p_rel
        if pp.exists():
            for ln in pp.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                r = json.loads(ln)
                pr = str(r.get("prompt", ""))
                if DEV_SHRD_RE.search(pr):
                    continue
                _add_q(str(r.get("id")), pr, pr if re.search(r"[\u0600-\u06ff]", pr) else "", "", p_rel, safety, "heldout_eval")

    # --- Item 6: "I don't know" / Honesty & Refusal Examples (strictly ks-Arab) ---
    idk_rows: list[dict[str, Any]] = []
    for i, ex in enumerate(HONESTY_IDK_EXAMPLES):
        q = canonicalize_kashmiri(ex["question"])["normalized"]
        a = canonicalize_kashmiri(ex["answer"])["normalized"]
        if DEV_SHRD_RE.search(q) or DEV_SHRD_RE.search(a):
            raise RuntimeError(f"Non-Perso-Arabic leak in IDK example {i}")
        qa = assess_kashmiri_text(a, QualityConfig(min_words=4))
        idk_rows.append({
            "id": f"idk-{i:02d}",
            "category": ex["category"],
            "question_ks": q,
            "question_en": ex["question_en"],
            "answer_ks": a,
            "answer_en": ex["answer_en"],
            "marks_per_word": qa.metrics.get("marks_per_word", 0.0),
            "qa_tier": qa.tier,
            "qa_passed": qa.passed,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": q},
                {"role": "assistant", "content": a},
            ],
            "review_status": "needs_native_review",
        })

    # Write all outputs
    def _write(name: str, rows: list[dict[str, Any]]) -> None:
        p = out_dir / name
        with p.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    _write("fact_cards_ks_arab.jsonl", fact_cards)
    _write("kashmir_wiki_corpus.jsonl", wiki_corpus)
    _write("wrong_answers_dpo.jsonl", wrong_dpo)
    _write("real_user_questions.jsonl", real_qs)
    _write("honesty_idk_examples.jsonl", idk_rows)

    # Hard assertion: ZERO Devanagari or Sharada across ALL generated files!
    for fn in ("fact_cards_ks_arab.jsonl", "kashmir_wiki_corpus.jsonl", "wrong_answers_dpo.jsonl", "real_user_questions.jsonl", "honesty_idk_examples.jsonl"):
        if DEV_SHRD_RE.search((out_dir / fn).read_text(encoding="utf-8")):
            raise RuntimeError(f"STRICT PURITY VIOLATION: Devanagari/Sharada leaked into {fn}")

    manifest = {
        "script": "ks-Arab (strictly Perso-Arabic Kashmiri; 0 Devanagari/Sharada)",
        "devanagari_or_sharada_hits": 0,
        "counts": {
            "fact_cards_ks_arab": len(fact_cards),
            "kashmir_wiki_corpus": len(wiki_corpus),
            "wrong_answers_dpo": len(wrong_dpo),
            "real_user_questions": len(real_qs),
            "honesty_idk_examples": len(idk_rows),
        },
        "fact_card_categories": dict(Counter(c["category"] for c in fact_cards)),
        "wiki_corpus_total_words": sum(w["word_count"] for w in wiki_corpus),
        "wiki_misses": wiki_misses,
        "idk_qa_passed": sum(1 for r in idk_rows if r["qa_passed"]),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--titles-json", type=Path, default=None, help="Optional JSON mapping category -> [ks.wikipedia.org titles]")
    parser.add_argument("--skip-network", action="store_true")
    args = parser.parse_args()
    build_knowledge_packs(out_dir=args.out_dir, extra_titles_json=args.titles_json, skip_network=args.skip_network)


if __name__ == "__main__":
    main()
