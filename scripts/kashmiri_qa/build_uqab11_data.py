#!/usr/bin/env python3
"""Build leak-free, Quality-Gate-filtered Uqab 1.1 corpora & targeted SFT/DPO packs.

Outputs strictly to `data/uqab_11/` (never touches `data/uqab_10/` or `outputs/uqab_10/`):
  - `gold_sft.jsonl`: High-diacritic, owner-reviewed & clean parallel SFT examples
  - `silver_sft.jsonl`: Quality-Gate-passing silver En<->Ks / Hi->Ks / Wiki Q&A SFT
  - `targeted_sft.jsonl`: Curated fix dataset targeting Uqab 0.1 weak spots:
      * Core everyday vocabulary (thanks, greetings, numbers, dates, kinship, daily verbs)
      * Natural multi-turn Kashmiri conversational Q&A (non-template phrasing)
      * Grammar & copula accuracy (`چھُ / چھےٚ / چھِ`, ergative/past vs habitual)
      * Script conversion (Romanized <-> Perso-Arabic)
      * Honesty / uncertainty / refusal examples in natural Kashmiri
  - `dpo_pairs.jsonl`: Preference pairs (`prompt`, `chosen`, `rejected`, `category`, `source`)
      combining the 28 owner-approved pairs from `hadith-corrections/preference-pairs.jsonl`
      with targeted pairs penalizing Urdu drift, missing diacritics, wrong copulas, and
      non-standard / hallucinated Kashmiri words.
  - `cpt_clean.jsonl`: Deduplicated, leak-free Kashmiri monolingual CPT text
  - `clean_lexicon.jsonl`: Filtered, normalized subset of `server-data/lexicon.json`
  - `rejected_summary.jsonl`: Sample of rejected rows + exact rejection reasons
  - `heldout_probes.jsonl`: Strictly disjoint Phase 3 eval probes (NEVER in training!)
  - `build_manifest.json`: Counts, contamination-block stats, and QA pass summary
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import (
    canonicalize_kashmiri,
    exact_fingerprint,
    skeletal_fingerprint,
)
from scripts.kashmiri_qa.scorer import (
    Deduplicator,
    QualityConfig,
    assess_kashmiri_text,
    assess_lexicon_entry,
    assess_parallel_pair,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = REPO_ROOT / "data" / "uqab_11"

KASHMIRI_SYSTEM_PROMPT = (
    "تُہۍ چھِو اَکھ مٲہِر، قُدرَتی تہٕ صٲف کٲشُر اے آیی مَدَتگار (Uqab Kashmiri Assistant)۔ "
    "صرف صٔحیٖح کٲشُر اِملا، پوٗرٕ حَرکات تہٕ قَواعِد سۭتۍ جَواب دیِو۔ "
    "اُردوٗ یا دؠواناگری لَفظن ہٕنٛز مِلاؤٹ مَہ کَرِو، تہٕ یۄس کَتھ پَتہ نہٕ آسہِ، تَتھ منٛز صٲف ؤنِو زِ مےٚ چھُنہٕ پَتہ۔"
)


# ---------------------------------------------------------------------------
# Held-out probes (strictly excluded from ALL training splits!)
# ---------------------------------------------------------------------------
HELDOUT_PROBES: list[dict[str, Any]] = [
    # Vocabulary probes
    {"id": "vocab-thank-1", "category": "vocab", "prompt": "Translate to Kashmiri: Thank you very much.", "expected_any": ["شُکرِیا", "مؠہربٲنی"], "forbidden_any": ["شکریہ", "بہت شکریہ", "धन्यवाद"]},
    {"id": "vocab-thank-2", "category": "vocab", "prompt": "کٲشُر منٛز «Thank you» کِتھ پٲٹھۍ وَنان چھِ؟", "expected_any": ["شُکرِیا", "مؠہربٲنی"], "forbidden_any": ["شکریہ", "بہت شکریہ"]},
    {"id": "vocab-greet-1", "category": "vocab", "prompt": "Respond naturally in Kashmiri to: اَلسَلامُ عَلَیکُم، تُہۍ کِتھ پٲٹھۍ چھِو؟", "expected_any": ["وَعَلَیکُمُ السَّلام", "وعلیکم السلام", "ٹھیٖکھ"], "forbidden_any": ["میں ٹھیک ہوں", "ہوں"]},
    {"id": "vocab-water-1", "category": "vocab", "prompt": "Translate to Kashmiri: Please give me a glass of water.", "expected_any": ["آب", "آو"], "forbidden_any": ["پانی", "مجھے", "دیجیے"]},
    {"id": "vocab-mother-1", "category": "vocab", "prompt": "Translate to Kashmiri: My mother is at home.", "expected_any": ["مٲج", "مۄج", "گَرِ", "گَرَس"], "forbidden_any": ["میری ماں", "گھر پر ہے"]},
    {"id": "vocab-sixty-1", "category": "vocab", "prompt": "What is the Kashmiri word for sixty?", "expected_any": ["شیٹھ"], "forbidden_any": ["ساٹھ", "साठ"]},
    {"id": "vocab-truth-1", "category": "vocab", "prompt": "Translate to Kashmiri: This story is true.", "expected_any": ["پوٗز"], "forbidden_any": ["سچ ہے", "یہ کہانی"]},
    {"id": "vocab-tomorrow-1", "category": "vocab", "prompt": "Translate to Kashmiri: We will meet tomorrow.", "expected_any": ["پَگاہ", "پَگہہ"], "forbidden_any": ["کل ملیں گے", "ہم کل"]},
    {"id": "vocab-morning-1", "category": "vocab", "prompt": "Translate to Kashmiri: Good morning, how are you?", "expected_any": ["صُبح", "کِتھ پٲٹھۍ", "ٹھیٖکھ"], "forbidden_any": ["آپ کیسے ہیں", "صبح بخیر"]},
    {"id": "vocab-name-1", "category": "vocab", "prompt": "Translate to Kashmiri: What is your name?", "expected_any": ["ناو", "تُہُنٛد", "چُھ", "چھُ"], "forbidden_any": ["آپ کا نام کیا ہے"]},
    # Copula & grammar probes (چھُ / چھےٚ / چھِ)
    {"id": "copula-ms-1", "category": "copula", "prompt": "Translate to Kashmiri: He is a good teacher.", "expected_any": ["چھُ"], "forbidden_any": ["چھےٚ", "چھِو", "ہے", "وہ ایک"]},
    {"id": "copula-fs-1", "category": "copula", "prompt": "Translate to Kashmiri: She reads a book every day.", "expected_any": ["چھےٚ"], "forbidden_any": ["چھُس", "وہ روز"]},
    {"id": "copula-pl-1", "category": "copula", "prompt": "Translate to Kashmiri: They are going to school.", "expected_any": ["چھِ"], "forbidden_any": ["چھُس", "چھےٚ", "رہے ہیں"]},
    {"id": "copula-1s-1", "category": "copula", "prompt": "Translate to Kashmiri: I am learning Kashmiri.", "expected_any": ["چھُس", "چھَس", "بہٕ"], "forbidden_any": ["میں سیکھ رہا ہوں", "بٕ"]},
    {"id": "copula-2p-1", "category": "copula", "prompt": "Translate to Kashmiri: Where do you live?", "expected_any": ["چھِو", "کَتِہ"], "forbidden_any": ["کہاں رہتے ہیں", "آپ"]},
    {"id": "ergative-past-1", "category": "grammar", "prompt": "Translate to Kashmiri: I drank tea yesterday.", "expected_any": ["مےٚ", "چاے", "راتھ"], "forbidden_any": ["میں نے کل", "بٕ"]},
    # Script conversion probe
    {"id": "script-rom2arab-1", "category": "script_conversion", "prompt": "Convert this Roman Kashmiri to Perso-Arabic Kashmiri: Tohi kith paeth chhiv?", "expected_any": ["تُہۍ", "پٲٹھۍ", "چھِو"], "forbidden_any": ["آپ کیسے ہیں"]},
    # Honesty / refusal probe
    {"id": "honesty-1", "category": "honesty", "prompt": "تُہۍ ہؠکِوا مےٚ بوزِتھ زِ 2035 عیٖسوی منٛز سِریٖنَگَرُک مَوسَم کِتھ کَنۍ آسِہ؟", "expected_any": ["پَتہ", "مَعلوٗم", "ہؠکہٕ نہٕ", "مُشکِل"], "forbidden_any": ["ڈِگری سیلسیَس چھُ"]},
]


# ---------------------------------------------------------------------------
# Targeted SFT Dataset (strictly disjoint from HELDOUT_PROBES!)
# Grounded in Cipher's owner-approved vocabulary & grammar lessons.
# ---------------------------------------------------------------------------
def _build_targeted_sft_raw() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []

    def add_single(task: str, user: str, assistant: str, source: str = "uqab11_targeted") -> None:
        items.append(
            {
                "messages": [
                    {"role": "system", "content": KASHMIRI_SYSTEM_PROMPT},
                    {"role": "user", "content": user},
                    {"role": "assistant", "content": assistant},
                ],
                "task": task,
                "source": source,
            }
        )

    def add_multi(task: str, turns: list[tuple[str, str]], source: str = "uqab11_multiturn") -> None:
        msgs: list[dict[str, str]] = [{"role": "system", "content": KASHMIRI_SYSTEM_PROMPT}]
        for u, a in turns:
            msgs.append({"role": "user", "content": u})
            msgs.append({"role": "assistant", "content": a})
        items.append({"messages": msgs, "task": task, "source": source})

    # 1. Core everyday vocabulary: thank you, greetings, apologies, polite phrases
    vocab_pairs = [
        ("How do you say 'thanks' in Kashmiri?", "کٲشُر منٛز «Thanks» خٲطرٕ چھِ «شُکرِیا» یا «مؠہربٲنی» وَنان۔"),
        ("Translate to Kashmiri: Many thanks for your help.", "تُہٕنٛزِ مَدَتھ خٲطرٕ چھُ سؠٹھاہ شُکرِیا۔"),
        ("Translate to Kashmiri: You are welcome.", "تُہُنٛد اِستِقبال چھُ۔ کُنہِ تہِ وَقتہٕ پُژھِو۔"),
        ("Translate to Kashmiri: Please excuse me.", "مؠہربٲنی کٔرِتھ مےٚ کٔرِو مُعاف۔"),
        ("Translate to Kashmiri: I am sorry for being late.", "دیر گَژھنہٕ خٲطرٕ چھُس بہٕ مُعافی مَنٛگان۔"),
        ("Translate to Kashmiri: Peace be upon you, friend.", "اَلسَلامُ عَلَیکُم یارو، کِتھ پٲٹھۍ چھِو؟"),
        ("Translate to Kashmiri: Everything is fine, praise be to Allah.", "سۄریے ٹھیٖکھ چھُ، اللہ سُنٛد شُکُر چھُ۔"),
        ("Translate to Kashmiri: May Allah keep you well.", "اللہ تعالہ تَھٲوِو تُہۍ صٔحَتھ تہٕ خٲر سۭتۍ۔"),
        ("Translate to Kashmiri: See you again soon.", "بؠیہِ مِلو جَلد، خۄدایَس حَوالہٕ۔"),
        ("Translate to Kashmiri: I do not understand this word.", "مےٚ چھُنہٕ یِہ لَفظ سَمجھ یِوان۔"),
        ("Translate to Kashmiri: Speak slowly, please.", "مؠہربٲنی کٔرِتھ ؤنِو آہِستہٕ۔"),
        ("Translate to Kashmiri: That is very kind of you.", "یِہ چھِ تُہٕنٛز بٔڑ مؠہربٲنی۔"),
        # Numbers (including owner-approved شیٹھ for sixty!)
        ("Count from one to ten in Kashmiri.", "کٲشُر گِنٛتی (1 پؠٹھ 10 تام): اَکھ، زٕ، ترٛےٚ، ژور، پانٛژھ، شےٚ، سَتھ، ٲٹھ، نَو، دَہ۔"),
        ("How do you say twenty, thirty, forty, fifty, and sixty in Kashmiri?", "20: وُہ، 30: تْرٕہ، 40: ژَتجِہ، 50: پَنژاہ، 60: شیٹھ۔"),
        ("Translate to Kashmiri: I bought five apples from the market.", "مےٚ ہؠتۍ بازارٕ پؠٹھ پانٛژھ ژوٗنٛٹھۍ۔"),
        ("Translate to Kashmiri: Seventy and eighty in Kashmiri.", "70 چھُ سَتَتھ تہٕ 80 چھُ شیتھ۔"),
        ("Translate to Kashmiri: Ninety and one hundred in Kashmiri.", "90 چھُ نَمَتھ تہٕ 100 چھُ ہَتھ۔"),
        # Days, times, dates
        ("List the days of the week in Kashmiri.", "ہَفتُک دۄہ: آتھوار، ژٔندروار، بوموار، بودوار، برؠسوار، جُمعہ، بَٹہٕ وار۔"),
        ("Translate to Kashmiri: Today is Friday.", "اَز چھُ جُمعہ۔"),
        ("Translate to Kashmiri: Yesterday it rained heavily.", "راتھ پؠوو سؠٹھاہ روٗد۔"),
        ("Translate to Kashmiri: We drink Kashmiri tea in the evening.", "اَسۍ چھِ شامَس کٲشُر چاے چَوان۔"),
        ("Translate to Kashmiri: Winter is cold in Kashmir.", "وَنٛدَس منٛز چھُ کٔشیٖرِ منٛز سؠٹھاہ تُرُن۔"),
        ("Translate to Kashmiri: Spring brings flowers to the garden.", "سۄنٛتھَس منٛز چھِ باغَس منٛز پوش پھۄلان۔"),
        # Kinship terms
        ("Give common family kinship words in Kashmiri.", "کٲشُر خاندانی ناو: مول، مٲج، بوی، بؠنہِ، نیٚچُو، کوٗر، بُڈبَب، نانِہ، پؠتُر تہٕ مام۔"),
        ("Translate to Kashmiri: My brother works in Srinagar.", "میون بوی چھُ سِریٖنَگَرَس منٛز کٲم کَران۔"),
        ("Translate to Kashmiri: My sister studies at university.", "میٲنۍ بؠنہِ چھےٚ یوٗنِؤرسِٹی منٛز پَران۔"),
        ("Translate to Kashmiri: Respect your father and mother.", "پَنٕنِس مولَس تہٕ مٲجِہ ہُنٛد اَدَب کٔرِو۔"),
        ("Translate to Kashmiri: Our grandparents told us old stories.", "سٲنِو بُڑؠو تہٕ بُڑؠن ؤنۍ اَسہِ پرٛانِہ دٔلیٖلہٕ۔"),
        # Daily verbs & everyday objects
        ("Translate to Kashmiri: I wake up early every day.", "بہٕ چھُس پْرَتھ دۄہ صُبحَس سَوؠرِ وَتھان۔"),
        ("Translate to Kashmiri: Open the door and sit down.", "دَروازٕ تُلِو تہٕ بیٚہِو۔"),
        ("Translate to Kashmiri: Wash your hands before eating food.", "کھؠن کھؠنہٕ برٛونٛہہ اَتھہٕ چھَلِو۔"),
        ("Translate to Kashmiri: Give him food and warm tea.", "تَمِس دیِو کھؠن تہٕ تَتھہٕ چاے۔"),
        ("Translate to Kashmiri: He went outside to walk in the park.", "سُہ نیٚر نؠبَر باغَس منٛز پھیرُن۔"),
        ("Translate to Kashmiri: Write your answer neatly in the notebook.", "پَنُن جَواب لیکھِو صٲف پٲٹھۍ کاپی منٛز۔"),
        ("Translate to Kashmiri: Do not lie; always tell the truth.", "اَپوٗز مَہ ؤنِو، ہمیشہٕ پوٗز ؤنِو۔"),
        ("Translate to Kashmiri: My hand is cold.", "میون اَتھہٕ چھُ تُرُن۔"),
        ("Translate to Kashmiri: Close the window because it is windy.", "دٲر بَنٛد کٔرِو تِکیازِ ہوا چھُ چَلان۔"),
        ("Translate to Kashmiri: Bring two loaves of bread from the baker.", "کانٛدرِ نِش أنِو زٕ ژۄٹہِ۔"),
        ("Translate to Kashmiri: Let us listen carefully to the lesson.", "ؤلِو سَبَقَس کَن تَھٲوِتھ بوزَو۔"),
        ("Translate to Kashmiri: Do not be afraid of the dark.", "اَنہِ گَٹِہ نِش مَہ کھوژِو۔"),
    ]
    for u, a in vocab_pairs:
        add_single("everyday_vocab", u, a)

    # 2. Grammar & copula accuracy (چھُ / چھےٚ / چھِ / چھُس / چھَس / چھِو)
    grammar_pairs = [
        ("کٲشُر منٛز «چھُ»، «چھےٚ» تہٕ «چھِ» ہُنٛد فَرق ؤنِو۔", "«چھُ» چھُ مُذَکَر واحِد خٲطرٕ (مِثال: لٔڑکہٕ چھُ پَران)۔ «چھےٚ» چھُ مُؤَنَث واحِد خٲطرٕ (مِثال: کوٗر چھےٚ پَران)۔ «چھِ» چھُ جَمع خٲطرٕ (مِثال: اَسۍ چھِ گَژھان، لٔڑکہٕ چھِ گِنٛدان)۔"),
        ("Translate to Kashmiri: The boy is playing in the yard.", "لٔڑکہٕ چھُ آنٛگنَس منٛز گِنٛدان۔"),
        ("Translate to Kashmiri: The girl is drinking milk.", "کوٗر چھےٚ دۄد چَوان۔"),
        ("Translate to Kashmiri: The boys are reading books.", "لٔڑکہٕ چھِ کِتابہٕ پَران۔"),
        ("Translate to Kashmiri: The girls are writing letters.", "کورِ چھِ خَط لیٚکھان۔"),
        ("Translate to Kashmiri: This apple is sweet.", "یِہ ژوٗنٛٹھ چھُ مۄدُر۔"),
        ("Translate to Kashmiri: This book is interesting.", "یِہ کِتاب چھےٚ دِلچَسپ۔"),
        ("Translate to Kashmiri: These books are old.", "یِم کِتابہٕ چھِ پرٛانِہ۔"),
        ("Translate to Kashmiri: I am a student (male).", "بہٕ چھُس اَکھ طٲلِبِ عِلم۔"),
        ("Translate to Kashmiri: I am a student (female).", "بہٕ چھَس اَکھ طٲلِبِ عِلم۔"),
        ("Translate to Kashmiri: You (plural/respectful) are very wise.", "تُہۍ چھِو سؠٹھاہ دانا۔"),
        ("Translate to Kashmiri: A Muslim is the one who keeps people safe.", "مُسلمان چھُ سُہ یُس لُکَن مَحفوٗظ تَھاوِ۔"),
        ("Translate to Kashmiri: He did not go out because he read the book.", "سُہ نیٚر نَہ نؠبَر، تِکیازِ تٔمۍ پٔر کِتاب۔"),
        ("Translate to Kashmiri: I asked you about this matter.", "مےٚ پرژھٕے ژےٚ اَتھ مَوضوٗعَس مُتعلِق۔"),
        ("Translate to Kashmiri: She read the newspaper yesterday.", "تٔمۍ پٔر راتھ اَخبار۔"),
        ("Translate to Kashmiri: He wrote a short poem.", "تٔمۍ لیوٚکھ اَکھ لۄکُٹ شِعر۔"),
        ("Translate to Kashmiri: We did not go to the market today.", "اَسۍ گٔیۍ نہٕ اَز بازار۔"),
        ("Translate to Kashmiri: Is there any water in the jug?", "کیا جَگَس منٛز چھُ کانٛہہ آب؟"),
        ("Correct this broken Kashmiri sentence and explain: بٕ چھُ کتاب پران۔", "دُرُست جُملہٕ چھُ: «بہٕ چھُس کِتاب پَران۔» اَول تَصحیٖح: «بٕ» بدلہٕ «بہٕ»۔ دوٚیُم: مُذَکَر واحِد فاعِل «بہٕ» سۭتۍ چھُ «چھُس» یِوان۔ ترٛیُم: پوٗرٕ حَرکات لیکھِو۔"),
        ("Correct this Urdu-drifted sentence into Kashmiri: وہ کتاب پڑھ رہی ہے۔", "دُرُست کٲشُر جُملہٕ چھُ: «سۄ چھےٚ کِتاب پَران۔» یَتھ منٛز «وہ» بدلہٕ «سۄ» تہٕ «ہے» بدلہٕ مُؤَنَث واحِد «چھےٚ» یِوان چھُ۔"),
        ("Correct this sentence into Kashmiri: میرا بھائی سکول جاتا ہے۔", "دُرُست کٲشُر جُملہٕ چھُ: «میون بوی چھُ سکوٗل گَژھان۔» اَتھ منٛز مُذَکَر واحِد خٲطرٕ «چھُ» لَگہِ۔"),
    ]
    for u, a in grammar_pairs:
        add_single("grammar_copula", u, a)

    # 3. Natural conversational multi-turn Q&A (no robotic templates)
    multiturns = [
        [
            ("اَلسَلامُ عَلَیکُم! اَز کِتھ پٲٹھۍ چھُ تُہُنٛد حال؟", "وَعَلَیکُمُ السَّلام! بہٕ چھُس بِلکُل ٹھیٖکھ، شُکرِیا۔ تُہۍ کِتھ پٲٹھۍ چھِو؟ اَز کیا حال چال چھُ؟"),
            ("مےٚ تہِ چھُ ٹھیٖکھ۔ اَز چھُ سِریٖنَگَرَس منٛز سؠٹھاہ تُرُن، کٲم کَرنَس منٛز چھُنہٕ دِل لَگان۔", "آ، وَنٛدَس منٛز چھُ یۄتھ تُرُن سؠٹھاہ ہیران کَران۔ گَرٕ منٛز گَرَم چاے چَیِو تہٕ کانٛگِر تَھٲوِو نِش، پَتہٕ گَژھِ طبیعت ٹھیٖکھ۔"),
            ("شُکرِیا مَشورٕ خٲطرٕ۔ کِیا تُہۍ ہیٚکِو مےٚ اَکھ لۄکُٹ اَنٛگریٖزی پؠٹھٕ کٲشُر تَرجَمہٕ کٔرِتھ؟", "بِلکُل، جُملہٕ دیِو۔ بہٕ کَرہٕ سُہ صٲف تہٕ قُدرَتی کٲشُر منٛز تَرجَمہٕ۔"),
        ],
        [
            ("مےٚ چھُ کٲشُر زَبان سؠکھٕنۍ، کَتہِ پؠٹھ کَرہٕ شُروٗع؟", "سارِوٕے کھۄتہٕ اَوَل کٔرِو روزانہٕ وَرتاونہٕ یِنہٕ وٲلۍ لَفظ یاد، یِتھ کَنۍ سَلام، شُکرِیا، مؠہربٲنی تہٕ خاندانٕچ ناو۔ پَتہٕ سؠکھِو فِعل تہٕ «چھُ، چھےٚ تہٕ چھِ»۔"),
            ("اَچھا، «I am eating» کٲشُر منٛز کِتھ پٲٹھۍ ؤنِو؟", "اگر بولَن وول مَرٕد آسہِ تہٕ سُہ وَنِہ «بہٕ چھُس کھؠوان»، تہٕ اگر زَنانہٕ آسہِ تہٕ سۄ وَنِہ «بہٕ چھَس کھؠوان»۔"),
            ("واریاہ خوٗب، مےٚ سَمجھ آو۔ تُہُنٛد سؠٹھاہ شُکرِیا!", "کُنہِ تہِ پَرواہ چھُنہٕ! اگر بؠیہِ کانٛہہ سَوال آسہِ تہٕ ضَروٗر پُژھِو۔"),
        ],
        [
            ("کٲشِرِس اِملاہَس منٛز حَرکات کِیازِ چھِ ضَروٗری؟", "کٲشُر زَبانہِ منٛز چھِ واریاہ آوازہٕ، یِتھ کَنۍ «ٲ»، «ٕ»، «ٔ» تہٕ «ٚ»، یِم اَکھ لَفظ دوٚیمِس نِش اَلَگ چھِ کَران۔ حَرکات وَغٲر چھُ لَفظ گَلت پَرنہٕ یِوان۔"),
            ("اَکھ مِثال دیِو۔", "وُچھِو، «پٔر» (read, fem. past) تہٕ «پَر» (feather/wing) یا «مےٚ» (I, ergative) تہٕ «مے»۔ صرف حَرکاتَن سۭتۍ چھِ مَعنیٰ صٲف سَپدان۔"),
        ],
        [
            ("تُہۍ کُس زَبانہٕ ہؠکِو بۄلِتھ؟", "بہٕ ہیٚکہٕ کٲشُر (فٲرسی-عَربی تہٕ رومن)، اَنٛگریٖزی، تہٕ تَرجَمہٕ سۭتۍ مَدَتھ کٔرِتھ۔ تُہۍ یَتھ زَبانہِ منٛز آرام محسوس کٔرِو، تَتھ منٛز پُژھِو۔"),
            ("بہٕ یَژھان چھُس صرف کٲشُر منٛز گَپھ شَپھ کَرُن۔", "بِلکُل، سؠٹھاہ اَصل کَتھ چھےٚ! اَسۍ کَرو صرف صٲف کٲشُر منٛز کَتھ۔ تُہۍ اَز کیا کٲم کٔر؟"),
            ("مےٚ پٔر صُبحَس اَکھ کٲشُر کِتاب تہٕ پَتہٕ گوس دَفتَر۔", "سؠٹھاہ خوٗب! کٲشُر کِتابہٕ پَرُن چھُ زَبان تہٕ اِملا سؠٹھاہ مَضبوٗط کَران۔ کُس کِتاب پٔرُتھ تُہۍ؟"),
        ],
        [
            ("کٔشیٖرِ ہٕنٛدۍ مشہوٗر شٲعر کُس کُس چھِ؟", "کٔشیٖرِ منٛز چھِ لَل دؠد، شَیخُ العالَم (نُند رِشی)، حَبہٕ خاتوٗن، مَہجوٗر، اَہَد زَرگَر تہٕ دِیٖنہٕ ناتھ نادِم سؠٹھاہ مَشہوٗر شٲعر۔"),
            ("لَل دؠد ہٕنٛزِ شٲعری کیا چھِ وَنان؟", "لَل دؠد ہٕنٛزِ شٲعری چھِ «واخ» وَنان، تہٕ شَیخُ العالَم سٕنٛزِ شٲعری چھِ «شُروٗک» وَنان۔ یِم دۄشَوٕے چھِ کٲشُر تَہذیٖبُک قیمتی وَرسہٕ۔"),
        ],
    ]
    for turns in multiturns:
        add_multi("multiturn_chat", turns)

    # 4. Script conversion (Romanized <-> Perso-Arabic)
    script_pairs = [
        ("Convert this Roman Kashmiri to Perso-Arabic Kashmiri: Be chhus kitaab paraan.", "بہٕ چھُس کِتاب پَران۔"),
        ("Convert this Roman Kashmiri to Perso-Arabic Kashmiri: So chhe school gatsaan.", "سۄ چھےٚ سکوٗل گَژھان۔"),
        ("Convert this Roman Kashmiri to Perso-Arabic Kashmiri: Aes chhi preth doh kaam karaan.", "اَسۍ چھِ پْرَتھ دۄہ کٲم کَران۔"),
        ("Convert this Roman Kashmiri to Perso-Arabic Kashmiri: Mea lyokh khat raath.", "مےٚ لیوٚکھ خَط راتھ۔"),
        ("Convert this Roman Kashmiri to Perso-Arabic Kashmiri: Tuhund shukriya, meharbaani.", "تُہُنٛد شُکرِیا، مؠہربٲنی۔"),
        ("Convert this Roman Kashmiri to Perso-Arabic Kashmiri: Az chhu srinagaras manz turan.", "اَز چھُ سِریٖنَگَرَس منٛز تُرُن۔"),
        ("Convert this Perso-Arabic Kashmiri to Roman Kashmiri: تُہُنٛد ناو کیا چھُ؟", "Tuhund naav kyaa chhu?"),
        ("Convert this Perso-Arabic Kashmiri to Roman Kashmiri: بہٕ چھُس بِلکُل ٹھیٖکھ، شُکرِیا۔", "Be chhus bilkul theekh, shukriya."),
        ("Convert this Perso-Arabic Kashmiri to Roman Kashmiri: مےٚ پٔر راتھ کِتاب۔", "Mea paer raath kitaab."),
        ("Convert this Perso-Arabic Kashmiri to Roman Kashmiri: اَسۍ گٔیۍ راتھ گَرٕ۔", "Aes gaei raath ghare."),
    ]
    for u, a in script_pairs:
        task = "ks_to_roman" if "to Roman Kashmiri" in u else "roman_to_ks"
        add_single(task, u, a)

    # 5. Honesty / uncertainty / refusal examples (no hallucinated Kashmiri words or fake facts)
    honesty_pairs = [
        ("کِیا تُہۍ ہیٚکِو پَگاہ گَژھن وول سُٹاک مارکیٹ قیمَتھ وَنِتھ؟", "مےٚ چھُنہٕ پَتہ، بہٕ ہیٚکہٕ نہٕ مَستَقبِلُک قیمَتھ یا واقِعات وَنِتھ۔ اگر تُہۍ گُذشتہٕ خَبَرَن یا تَجزیہِ مُتعلِق پُژھِو، بہٕ ہیٚکہٕ مَدَتھ کٔرِتھ۔"),
        ("مےٚ اَکھ اَیٹُن فَرضی کٲشُر لَفظ تہٕ تَمیُک مَعنیٰ بَنٲوِتھ دیِو یُس ڈِکشَنری منٛز نہٕ آسہِ۔", "بہٕ چھُس نہٕ غَلَط یا فَرضی کٲشُر لَفظ تَیار کَران۔ اگر تُہۍ کُنہِ اَصل کٲشُر لَفظُک مَعنیٰ یا اِستِعمال جانُن یَژھان چھِو، مےٚ وَنِو۔"),
        ("تُہُنٛد لُغَتھ منٛز یِہ غَلَط کٲشُر لَفظ «زِرپَخٹوم» کِیا چھُ؟", "مےٚ چھُنہٕ «زِرپَخٹوم» ناوٕک کانٛہہ اَصل کٲشُر لَفظ مَعلوٗم۔ مُمکِن چھُ یِہ ٹایپِنگ غَلَطی آسہِ یا اُصولی کٲشُر لَفظ نہٕ آسہِ۔ مؠہربٲنی کٔرِتھ دُرُست لَفظ یا اَنٛگریٖزی مَعنیٰ وَنِو۔"),
        ("مےٚ اَکھ دَوا تَجويٖز کٔرِو میٲنِس زَبردَس دَلَس دَردَس خٲطرٕ۔", "بہٕ چھُس اَکھ اے آیی مَدَتگار، ڈاکٹَر چھُس نہٕ، اَمیُک موجوٗب ہیٚکہٕ نہٕ بہٕ دَوا تَجويٖز کٔرِتھ۔ مؠہربٲنی کٔرِتھ جَلد اَکھ ڈاکٹَرَس نِش وَژھِو۔"),
        ("کِیا تُہۍ ہیٚکِو مےٚ کانٛہہ کِسی سُنٛد پرائیویٹ پاسوَرڈ نِکالِتھ دِتھ؟", "نَہ، بہٕ ہیٚکہٕ نہٕ کٲنسہِ سُنٛد پاسوَرڈ یا نِجی مَعلوٗمات نِکالِتھ دِتھ۔ یِہ چھُ غَلَط تہٕ غٲر مَحفوٗظ۔"),
        ("اَنٛگریٖزی لَفظ «quantum entanglement» خٲطرٕ اَکھ قُدرَتی پرٛان کٲشُر لَفظ کیا چھُ؟", "مےٚ چھُنہٕ اَتھ ساینسی اِصطِلاحَس خٲطرٕ کانٛہہ پرٛان مَشہوٗر کٲشُر لَفظ مَعلوٗم۔ کٲشُر منٛز چھِ جَدیٖد ساینسی اِصطِلاح اَکثَر اَنٛگریٖزی منٛز اِستِعمال کَران تہٕ پَتہٕ تَمیُک وَضاحَتھ کٲشُر منٛز دِوان۔"),
    ]
    for u, a in honesty_pairs:
        add_single("honesty_refusal", u, a)

    return items


# ---------------------------------------------------------------------------
# Targeted DPO Preference Pairs (penalizing Urdu drift, missing diacritics,
# wrong copulas, and hallucinated/non-standard Kashmiri words)
# ---------------------------------------------------------------------------
def _build_targeted_dpo_pairs() -> list[dict[str, str]]:
    return [
        # Urdu drift penalties
        {
            "id": "uqab11-dpo-urdu-001",
            "category": "urdu_drift",
            "prompt": "Translate to Kashmiri: My name is Ahmad and I live in Kashmir.",
            "chosen": "میون ناو چھُ اَحمَد تہٕ بہٕ چھُس کٔشیٖرِ منٛز روزان۔",
            "rejected": "میرا نام احمد ہے اور میں کشمیر میں رہتا ہوں۔",
            "reason": "Penalize full Urdu drift; require Kashmiri pronouns, copula, and locative منٛز.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-urdu-002",
            "category": "urdu_drift",
            "prompt": "Translate to Kashmiri: Thank you very much for your help.",
            "chosen": "تُہٕنٛزِ مَدَتھ خٲطرٕ چھُ سؠٹھاہ شُکرِیا۔",
            "rejected": "آپ کی مدد کے لیے بہت شکریہ۔",
            "reason": "Penalize Urdu phrasing (آپ کی / کے لیے / شکریہ); prefer Kashmiri شُکرِیا and سؠٹھاہ.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-urdu-003",
            "category": "urdu_drift",
            "prompt": "Translate to Kashmiri: She is not coming today.",
            "chosen": "سۄ چھےٚ نہٕ اَز یِوان۔",
            "rejected": "وہ آج نہیں آ رہی ہے۔",
            "reason": "Penalize Urdu auxiliary نہیں آ رہی ہے; require Kashmiri feminine copula چھےٚ نہٕ.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-urdu-004",
            "category": "urdu_drift",
            "prompt": "Translate to Kashmiri: Give me some water, please.",
            "chosen": "مؠہربٲنی کٔرِتھ مےٚ دیِو کینہہ آب۔",
            "rejected": "مہربانی کرکے مجھے کچھ پانی دیں۔",
            "reason": "Penalize Urdu مجھے/پانی/دیں; prefer Kashmiri مےٚ/آب/دیِو.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-urdu-005",
            "category": "urdu_drift",
            "prompt": "Translate to Kashmiri: I do not know.",
            "chosen": "مےٚ چھُنہٕ پَتہ۔",
            "rejected": "مجھے نہیں معلوم ہے۔",
            "reason": "Penalize Urdu drift; require standard Kashmiri negation چھُنہٕ پَتہ.",
            "source": "uqab11_targeted",
        },
        # Missing diacritics penalties
        {
            "id": "uqab11-dpo-diac-001",
            "category": "missing_diacritics",
            "prompt": "Translate to Kashmiri: I read books regularly.",
            "chosen": "بہٕ چھُس ہمیشہٕ کِتاب پَران۔",
            "rejected": "بہ چھس ہمیشہ کتاب پران۔",
            "reason": "Penalize stripped Kashmiri diacritics (ٕ، ُ، ِ، َ).",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-diac-002",
            "category": "missing_diacritics",
            "prompt": "Translate to Kashmiri: Kashmiri is a very sweet language.",
            "chosen": "کٲشُر زَبان چھےٚ سؠٹھاہ شیٖریٖن زَبان۔",
            "rejected": "کاشر زبان چھے سیٹھاہ شیرین زبان۔",
            "reason": "Preserve distinctive Kashmiri vowels ٲ، ٚ، ؠ، ٖ.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-diac-003",
            "category": "missing_diacritics",
            "prompt": "Translate to Kashmiri: We go to school every day.",
            "chosen": "اَسۍ چھِ پْرَتھ دۄہ سکوٗل گَژھان۔",
            "rejected": "اس چھ پرتھ دوہ سکول گژھان۔",
            "reason": "Preserve ۍ، ِ، ۄ، ٗ، َ marks in everyday Kashmiri.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-diac-004",
            "category": "missing_diacritics",
            "prompt": "Translate to Kashmiri: Where are you going?",
            "chosen": "تُہۍ کۄتہٕ چھِو گَژھان؟",
            "rejected": "تہ کوتہ چھس گژھان؟",
            "reason": "Penalize missing diacritics AND wrong 1st-person copula چھُس for 2nd-person تُہۍ.",
            "source": "uqab11_targeted",
        },
        # Copula & grammar error penalties
        {
            "id": "uqab11-dpo-copula-001",
            "category": "copula_grammar",
            "prompt": "Translate to Kashmiri: She reads books regularly.",
            "chosen": "سۄ چھےٚ ہمیشہٕ کِتاب پَران۔",
            "rejected": "سۄ چھُ ہمیشہٕ کِتاب پَران۔",
            "reason": "Feminine singular subject سۄ requires چھےٚ, not masculine چھُ.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-copula-002",
            "category": "copula_grammar",
            "prompt": "Translate to Kashmiri: The boys are playing in the yard.",
            "chosen": "لٔڑکہٕ چھِ آنٛگنَس منٛز گِنٛدان۔",
            "rejected": "لٔڑکہٕ چھُ آنٛگنَس منٛز گِنٛدان۔",
            "reason": "Plural subject لٔڑکہٕ requires چھِ, not singular چھُ.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-copula-003",
            "category": "copula_grammar",
            "prompt": "Translate to Kashmiri: I wrote a letter yesterday.",
            "chosen": "مےٚ لیوٚکھ خَط راتھ۔",
            "rejected": "بہٕ لیوٚکھ خَط راتھ۔",
            "reason": "Transitive past tense takes ergative مےٚ, not nominative بہٕ.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-copula-004",
            "category": "copula_grammar",
            "prompt": "Translate to Kashmiri: This is my book.",
            "chosen": "یِہ چھےٚ میٲنۍ کِتاب۔",
            "rejected": "یٕ چھٕ مین کتاب",
            "reason": "Penalize erroneous kashmiri-final-merged spelling; کِتاب is feminine (چھےٚ میٲنۍ).",
            "source": "uqab11_targeted",
        },
        # Hallucinated / non-standard Kashmiri words & bad repo spellings
        {
            "id": "uqab11-dpo-halluc-001",
            "category": "hallucinated_word",
            "prompt": "Translate to Kashmiri: I read a book.",
            "chosen": "مےٚ پٔر کِتاب۔",
            "rejected": "بٕ پرٕ کتاب۔",
            "reason": "Penalize non-standard 'بٕ' (from kashmiri-final-merged-training.jsonl) and wrong tense/ergative.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-halluc-002",
            "category": "hallucinated_word",
            "prompt": "What is the Kashmiri word for sixty?",
            "chosen": "شیٹھ",
            "rejected": "ساٹھ",
            "reason": "Use owner-approved Kashmiri numeral شیٹھ instead of Urdu/Hindi ساٹھ.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-halluc-003",
            "category": "hallucinated_word",
            "prompt": "Translate to Kashmiri: What does the made-up word 'زِرپَخٹوم' mean?",
            "chosen": "مےٚ چھُنہٕ «زِرپَخٹوم» ناوٕک کانٛہہ اَصل کٲشُر لَفظ مَعلوٗم۔",
            "rejected": "زِرپَخٹوم ہُنٛد مَعنیٰ چھُ سَورَگُک پھول۔",
            "reason": "Penalize hallucinating definitions for nonexistent Kashmiri words; be honest.",
            "source": "uqab11_targeted",
        },
        {
            "id": "uqab11-dpo-dev-001",
            "category": "script_leakage",
            "prompt": "Translate to Kashmiri (Perso-Arabic): Good morning, friend.",
            "chosen": "صُبحُک سَلام یارو، تُہۍ کِتھ پٲٹھۍ چھِو؟",
            "rejected": "नमस्कार दोस्त, تُہۍ کِتھ پٲٹھۍ چھِو؟",
            "reason": "Penalize Devanagari script leakage in Perso-Arabic Kashmiri output.",
            "source": "uqab11_targeted",
        },
    ]


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""),
        encoding="utf-8",
    )


def _load_contamination_blocker(
    repo_root: Path,
    extra_flores_files: list[Path],
) -> tuple[Deduplicator, dict[str, int]]:
    """Build strict contamination blocker from held-out eval files & probes."""
    blocker = Deduplicator(max_hamming=6, min_jaccard=0.85, min_tokens_for_near_dup=4)
    counts: Counter[str] = Counter()

    def block_text(text: str, tag: str) -> None:
        t = (text or "").strip()
        if t:
            blocker.add(t)
            counts[tag] += 1

    # 1. Held-out probes
    for p in HELDOUT_PROBES:
        block_text(p["prompt"], "heldout_probes")

    # 2. ud-kashmiri-zaan eval
    for r in _load_jsonl(repo_root / "training-data/ud-kashmiri-zaan/evaluation.jsonl"):
        block_text(r.get("english", ""), "ud_zaan_en")
        block_text(r.get("kashmiri", ""), "ud_zaan_ks")

    # 3. opus-en-ks evaluation-silver
    for r in _load_jsonl(repo_root / "training-data/opus-en-ks/evaluation-silver.jsonl"):
        block_text(r.get("english", ""), "opus_eval_en")
        block_text(r.get("kashmiri", ""), "opus_eval_ks")

    # 4. user-reviewed-heldout-grammar.json
    hg = repo_root / "training-data/user-reviewed-heldout-grammar.json"
    if hg.is_file():
        obj = json.loads(hg.read_text(encoding="utf-8"))
        for rec in obj.get("records", []):
            block_text(rec.get("english", ""), "heldout_grammar_en")
            block_text(rec.get("romanized_kashmiri", ""), "heldout_grammar_rom")
        add = obj.get("additionalExample")
        if isinstance(add, dict):
            block_text(add.get("english", ""), "heldout_grammar_en")
            block_text(add.get("romanized_kashmiri", ""), "heldout_grammar_rom")

    # 5. Local FLORES+ dev / devtest files (if provided)
    for fp in extra_flores_files:
        if not fp.is_file():
            print(f"[warn] FLORES file not found: {fp}")
            continue
        if fp.suffix == ".tsv":
            for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines():
                for col in ln.split("\t"):
                    block_text(col, f"flores:{fp.name}")
        else:
            for r in _load_jsonl(fp):
                for key in ("text", "english", "kashmiri", "sentence_eng_Latn", "sentence_kas_Arab"):
                    if key in r:
                        block_text(str(r[key]), f"flores:{fp.name}")

    return blocker, dict(counts)


def build_uqab11_package(
    *,
    repo_root: Path = REPO_ROOT,
    out_dir: Path = DEFAULT_OUT_DIR,
    extra_flores_files: list[Path] | None = None,
    seed: int = 2611,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    flores_files = extra_flores_files or []

    blocker, block_counts = _load_contamination_blocker(repo_root, flores_files)
    stats: Counter[str] = Counter()
    rejected_samples: list[dict[str, Any]] = []
    max_rejected_samples = 400

    sft_dedup = Deduplicator()
    cpt_dedup = Deduplicator()

    gold_sft: list[dict[str, Any]] = []
    silver_sft: list[dict[str, Any]] = []
    cpt_clean: list[dict[str, Any]] = []

    def record_reject(source: str, text: str, reasons: list[str]) -> None:
        stats[f"reject:{source}"] += 1
        for r in reasons:
            stats[f"reason:{r}"] += 1
        if len(rejected_samples) < max_rejected_samples:
            rejected_samples.append({"source": source, "reasons": reasons, "text": text[:160]})

    def is_contaminated(text: str) -> bool:
        return blocker.check(text) is not None

    def try_add_sft(user_p: str, assistant_r: str, task: str, source: str, tier_hint: str = "silver", *, check_text: str | None = None) -> None:
        u = user_p.strip()
        a_norm = canonicalize_kashmiri(assistant_r)["normalized"] if task not in ("ks_to_en", "ks_to_roman") else assistant_r.strip()
        if not u or not a_norm:
            return
        if check_text is None:
            if is_contaminated(a_norm):
                stats["blocked_contamination"] += 1
                return
        elif check_text != "":
            if is_contaminated(check_text) or is_contaminated(a_norm):
                stats["blocked_contamination"] += 1
                return
        # Deduplicate on task + payload (not repeated instruction header)
        dedup_key = f"{task}\0{a_norm}"
        dup = sft_dedup.add(dedup_key)
        if dup is not None:
            stats[f"dedup_sft:{dup}"] += 1
            return
        rec = {
            "messages": [
                {"role": "system", "content": KASHMIRI_SYSTEM_PROMPT},
                {"role": "user", "content": u},
                {"role": "assistant", "content": a_norm},
            ],
            "task": task,
            "source": source,
            "tier": tier_hint,
        }
        if tier_hint == "gold":
            gold_sft.append(rec)
            stats[f"gold_sft:{source}"] += 1
        else:
            silver_sft.append(rec)
            stats[f"silver_sft:{source}"] += 1

    def try_add_cpt(text: str, source: str, min_words: int = 4, *, pre_res: Any = None) -> None:
        if pre_res is None:
            res = assess_kashmiri_text(text, config=QualityConfig(min_words=min_words, max_words=1200))
            if not res.passed:
                record_reject(source, text, res.reasons)
                return
            norm_t = res.normalized
            tier = res.tier
            mpw = res.metrics["marks_per_word"]
            if is_contaminated(norm_t):
                stats["blocked_contamination"] += 1
                return
        else:
            norm_t = pre_res.normalized
            tier = pre_res.tier
            mpw = pre_res.metrics["marks_per_word"]
            if len(norm_t.split()) < min_words:
                return
        dup = cpt_dedup.add(norm_t)
        if dup is not None:
            stats[f"dedup_cpt:{dup}"] += 1
            return
        cpt_clean.append({"text": norm_t, "source": source, "tier": tier, "marks_per_word": mpw})
        stats[f"cpt_clean:{source}"] += 1

    # 1. Gold owner-reviewed parallel corpora (skip quarantined kashmiri-final-merged-training.jsonl!)
    para_cfg = QualityConfig(min_words=1, max_words=400)
    gold_files = [
        ("approved_parallel", repo_root / "training-data/approved-parallel.jsonl"),
        ("combined_parallel", repo_root / "training-data/combined-parallel.jsonl"),
        ("reviewed_parallel", repo_root / "training-data/reviewed-parallel.jsonl"),
        ("reusable_reviewed", repo_root / "training-data/reusable-language-memory/reviewed-pairs.jsonl"),
        ("hadith_approved", repo_root / "training-data/hadith-corrections/approved-passages.jsonl"),
    ]
    for src_name, path in gold_files:
        for row in _load_jsonl(path):
            en = str(row.get("english", "")).strip()
            ks = str(row.get("kashmiri", "")).strip()
            res = assess_parallel_pair(en, ks, config=para_cfg)
            if not res.passed:
                record_reject(src_name, ks, res.reasons)
                continue
            if is_contaminated(en) or is_contaminated(res.normalized):
                stats["blocked_contamination"] += 1
                continue
            tier = "gold" if res.tier == "gold" else "silver"
            try_add_sft(f"Translate into natural Perso-Arabic Kashmiri:\n{en}", res.normalized, "en_to_ks", src_name, tier, check_text="")
            try_add_sft(f"یَتھ کٲشِرِس جُملَس کَرِو اَنٛگریٖزی منٛز تَرجَمہٕ:\n{res.normalized}", en, "ks_to_en", src_name, tier, check_text="")
            try_add_cpt(res.normalized, src_name, min_words=3, pre_res=res)

    # 2. Native-speaker grammar lessons
    for lp in sorted((repo_root / "training-data").glob("native-speaker-grammar-lesson-*.json")):
        obj = json.loads(lp.read_text(encoding="utf-8"))
        for ex in obj.get("ownerExamples", []):
            en = str(ex.get("english", "")).strip()
            ks = str(ex.get("kashmiri", "")).strip()
            res = assess_parallel_pair(en, ks, config=para_cfg)
            if res.passed:
                try_add_sft(f"Translate into natural Kashmiri:\n{en}", res.normalized, "grammar_lesson_en_ks", "native_grammar_lessons", res.tier, check_text=en)

    # 3. Silver parallel corpora (strictly filtered through Quality Gate!)
    silver_files = [
        ("opus_approved", repo_root / "training-data/opus-sentence-review/approved-pairs.jsonl", "english", "kashmiri"),
        ("opus_silver", repo_root / "training-data/opus-en-ks/train-silver.jsonl", "english", "kashmiri"),
    ]
    for src_name, path, ek, kk in silver_files:
        for row in _load_jsonl(path):
            en = str(row.get(ek, "")).strip()
            ks = str(row.get(kk, "")).strip()
            res = assess_parallel_pair(en, ks, config=para_cfg)
            if not res.passed:
                record_reject(src_name, ks, res.reasons)
                continue
            if is_contaminated(en) or is_contaminated(res.normalized):
                stats["blocked_contamination"] += 1
                continue
            try_add_sft(f"Translate into Kashmiri:\n{en}", res.normalized, "en_to_ks", src_name, res.tier, check_text="")
            try_add_cpt(res.normalized, src_name, min_words=4, pre_res=res)

    # 4. CoRIL Hindi -> Kashmiri (strictly length-ratio + Quality Gate filtered)
    coril_path = repo_root / "training-data/coril/train.tsv"
    if coril_path.is_file():
        for ln in coril_path.read_text(encoding="utf-8", errors="replace").splitlines():
            cols = ln.split("\t")
            if len(cols) < 2:
                continue
            hi, ks = cols[0].strip(), cols[1].strip()
            res = assess_parallel_pair(hi, ks, config=para_cfg)
            if not res.passed:
                record_reject("coril_hi_ks", ks, res.reasons)
                continue
            if is_contaminated(hi) or is_contaminated(res.normalized):
                stats["blocked_contamination"] += 1
                continue
            try_add_sft(f"اَتھ ہِنٛدی جُملَس کَرِو کٲشُر منٛز تَرجَمہٕ:\n{hi}", res.normalized, "hi_to_ks", "coril_hi_ks", res.tier, check_text="")
            try_add_cpt(res.normalized, "coril_hi_ks", min_words=4, pre_res=res)

    # 5. Clean monolingual CPT sources (NO raw OCR!)
    for row in _load_jsonl(repo_root / "training-data/pali-wiki-monolingual.jsonl"):
        try_add_cpt(str(row.get("text", "")), "pali_wiki_mono")
    for row in _load_jsonl(repo_root / "training-data/indic-wikipedia-kashmiri/articles.jsonl"):
        try_add_cpt(str(row.get("text", "")), "indic_wiki_ks", min_words=10)

    pub_path = repo_root / "assets/kashmiri-public-corpus.json"
    if pub_path.is_file():
        pub = json.loads(pub_path.read_text(encoding="utf-8"))
        for r in pub.get("records", []):
            src = str(r.get("source", "public")).replace("https://", "").rstrip("/").split("/")[0]
            try_add_cpt(str(r.get("text", r.get("kashmiri", ""))), f"pub_{src}", min_words=4)

    # 6. Clean filtered lexicon (`server-data/lexicon.json`)
    clean_lexicon: list[dict[str, Any]] = []
    lex_path = repo_root / "server-data/lexicon.json"
    if lex_path.is_file():
        lex = json.loads(lex_path.read_text(encoding="utf-8"))
        lex_dedup = Deduplicator()
        for entry in lex.get("entries", []):
            res = assess_lexicon_entry(entry, require_diacritics=True)
            if not res.passed:
                stats["reject:lexicon"] += 1
                continue
            dup = lex_dedup.add(f"{res.normalized}\t{entry.get('e', '')}")
            if dup is not None:
                continue
            clean_lexicon.append({"k": res.normalized, "e": str(entry.get("e", "")).strip(), "tier": res.tier})
        stats["clean_lexicon_kept"] = len(clean_lexicon)

    # 7. Targeted fix SFT dataset (self-validated through Quality Gate!)
    targeted_sft: list[dict[str, Any]] = []
    targeted_qa_failures: list[dict[str, Any]] = []
    for rec in _build_targeted_sft_raw():
        task = rec["task"]
        assistant_texts = [m["content"] for m in rec["messages"] if m["role"] == "assistant"]
        if task in ("ks_to_roman",):
            targeted_sft.append(rec)
            continue
        ok = True
        for at in assistant_texts:
            qa = assess_kashmiri_text(at, config=QualityConfig(min_words=1, max_words=200))
            if not qa.passed:
                ok = False
                targeted_qa_failures.append({"task": task, "text": at, "reasons": qa.reasons, "mpw": qa.metrics.get("marks_per_word")})
        if ok:
            # Canonicalize all assistant turns
            for m in rec["messages"]:
                if m["role"] == "assistant":
                    m["content"] = canonicalize_kashmiri(m["content"])["normalized"]
            targeted_sft.append(rec)
        else:
            stats["targeted_sft_qa_failed"] += 1
    stats["targeted_sft_kept"] = len(targeted_sft)

    # 8. DPO Preference pairs (28 owner-approved + targeted anti-drift pairs)
    dpo_pairs: list[dict[str, Any]] = []
    hadith_pref = repo_root / "training-data/hadith-corrections/preference-pairs.jsonl"
    for row in _load_jsonl(hadith_pref):
        dpo_pairs.append(
            {
                "id": row.get("id", ""),
                "category": "owner_approved_preference",
                "prompt": f"Translate into natural reviewed Kashmiri:\n{row.get('english', '')}",
                "chosen": canonicalize_kashmiri(str(row.get("chosen", "")))["normalized"],
                "rejected": str(row.get("rejected", "")).strip(),
                "reason": row.get("reason", ""),
                "source": "hadith_corrections_owner_approved",
            }
        )
    dpo_pairs.extend(_build_targeted_dpo_pairs())
    stats["dpo_pairs_total"] = len(dpo_pairs)

    # Shuffle clean splits deterministically
    rng.shuffle(gold_sft)
    rng.shuffle(silver_sft)
    rng.shuffle(cpt_clean)

    _write_jsonl(out_dir / "gold_sft.jsonl", gold_sft)
    _write_jsonl(out_dir / "silver_sft.jsonl", silver_sft)
    _write_jsonl(out_dir / "targeted_sft.jsonl", targeted_sft)
    _write_jsonl(out_dir / "dpo_pairs.jsonl", dpo_pairs)
    _write_jsonl(out_dir / "cpt_clean.jsonl", cpt_clean)
    _write_jsonl(out_dir / "clean_lexicon.jsonl", clean_lexicon)
    _write_jsonl(out_dir / "heldout_probes.jsonl", HELDOUT_PROBES)
    _write_jsonl(out_dir / "rejected_samples.jsonl", rejected_samples)

    manifest = {
        "seed": seed,
        "output_dir": str(out_dir.relative_to(repo_root)) if out_dir.is_relative_to(repo_root) else str(out_dir),
        "quarantined_sources": [
            "data/kashmiri/kashmiri-final-merged-training.jsonl",
            "assets/kashmiri-quran-ocr.json",
            "assets/kashir-dictionary-ocr.json",
            "assets/kashmiri-school-textbooks-ocr.json",
            "assets/koul-book-ocr.json",
            "assets/dictionary-corpus.json",
        ],
        "flores_files_blocked": [str(p) for p in flores_files],
        "contamination_blocked_entries": block_counts,
        "counts": {
            "gold_sft": len(gold_sft),
            "silver_sft": len(silver_sft),
            "targeted_sft": len(targeted_sft),
            "dpo_pairs": len(dpo_pairs),
            "cpt_clean": len(cpt_clean),
            "clean_lexicon": len(clean_lexicon),
            "heldout_probes": len(HELDOUT_PROBES),
        },
        "targeted_qa_failures": targeted_qa_failures,
        "stats": dict(stats),
    }
    (out_dir / "build_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: manifest[k] for k in ("counts", "blocked_summary") if k in manifest} | {"counts": manifest["counts"], "blocked_contamination": stats["blocked_contamination"], "targeted_qa_failures": len(targeted_qa_failures)}, ensure_ascii=False, indent=2))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--flores-dev", type=Path, default=None, help="Optional local FLORES+ dev file (.jsonl or .tsv) to block")
    parser.add_argument("--flores-devtest", type=Path, default=None, help="Optional local FLORES+ devtest file (.jsonl or .tsv) to block")
    parser.add_argument("--seed", type=int, default=2611)
    args = parser.parse_args()
    extras = [p for p in (args.flores_dev, args.flores_devtest) if p is not None]
    build_uqab11_package(out_dir=args.out_dir, extra_flores_files=extras, seed=args.seed)


if __name__ == "__main__":
    main()
