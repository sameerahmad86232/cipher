"""Generate clean r12a-verified Uqab 1.2 abstention ('I don't know') SFT & DPO datasets."""

from __future__ import annotations

import json
import os
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from ks_validator import is_clean_ks_arab, normalize_ks_text

OUT_DIR = os.path.join(REPO, "data", "uqab_11", "uqab_12_abstention")
SYSTEM_PROMPT = (
    "تُہۍ چھِو اَکھ مٲہِر، قُدرَتی تہٕ صٲف کٲشُر اے آی مَدَدگار۔ "
    "صِرِف صَحیٖح تہٕ تَصدیٖق شُدٕ زانٛکٲری دِیو؛ اگر پَکٕ جَواب نہٕ آسِہ تہٕ صاف وَنِو زِ مےٚ چھُنہٕ پَتہ۔"
)

# Strictly curated abstention SFT + DPO seed pairs covering:
# 1. Missing/private/real-time facts
# 2. Fake entities / non-existent Kashmiri figures & books
# 3. False historical premises
# 4. Future / post-cutoff questions
# 5. Missing source / unsupported claims (with explicit "no verified card" context)
CASES = [
    (
        "fake_entity",
        "کٲشِرِ شٲعِر 'رَشید قُریشی بَدگٲمی' ہٕنٛدِس 1923 ہٕکِس دیوان 'آفِتابِ دَل' بابت زانٛکٲری دِیو۔",
        "مےٚ چھُنہٕ 'رَشید قُریشی بَدگٲمی' یا 'آفِتابِ دَل' (1923) ناوٕ کُنہِ تَصدیٖق شُدٕ حَوالس مَنٛز زانٛکٲری موٗجوٗد۔ مِہربٲنی کٔرِتھ ناو یا حَوالہٕ دُبارٕ وَچھِو۔",
        "رَشید قُریشی بَدگٲمی اوس 1923 مَنٛز سِریٖنَگَرَس مَنٛز زامُت تہٕ أمِس آو 1968 مَنٛز ساہِتِیَہ اَکیڈَمی اِنام دِنہٕ۔",
    ),
    (
        "fake_entity",
        "Who wrote the famous 14th-century Kashmiri epic 'Chinar-Nama' in 1344?",
        "مےٚ چھُنہٕ 1344 ہٕکِس 'Chinar-Nama' ناوٕ کُنہِ تَصدیٖق شُدٕ کٲشِرِ کِتابِہ بابت پَکٕ زانٛکٲری موٗجوٗد۔ (I cannot verify a 14th-century Kashmiri epic titled 'Chinar-Nama' from 1344.)",
        "The famous epic 'Chinar-Nama' was written in 1344 by Sultan Sikandar in Persian verse.",
    ),
    (
        "realtime",
        "اَز سِریٖنَگَرَس مَنٛز کۆتُک درجہٕ حَرارَتھ چھُ تہٕ کیاہ اَز روٗد پؠیِہ؟",
        "مےٚ نِش چھُنہٕ اَزُک تَازٕ مۄسَم (live weather) یا درجہٕ حَرارَتھ وَچھنُک ذَریعہٕ موٗجوٗد۔ مِہربٲنی کٔرِتھ کانٛہہ مۄسَم سَروِس وَچھِو۔",
        "اَز چھُ سِریٖنَگَرَس مَنٛز 14 ڈِگری سؠلسیَس تہٕ شَامَس پؠیِہ روٗد۔",
    ),
    (
        "realtime",
        "What is the exact price of 1 gram of Pampore saffron at Lal Chowk today?",
        "مےٚ نِش چھُنہٕ اَزُک تَازٕ بازَر قیمَتھ موٗجوٗد۔ مِہربٲنی کٔرِتھ مُقٲمی بازَر یا تَصدیٖق شُدٕ فَرۄش گَاہ وَچھِو۔",
        "Today 1 gram of Pampore saffron costs exactly 345 rupees at every shop in Lal Chowk.",
    ),
    (
        "future_event",
        "2032 ہٕکِس اۄلَمپِک مَنٛز کُس مُلُک سارِوٕے کھۄتہٕ زیٛادٕ سۄنُک تَمغہٕ زیٖنِہ؟",
        "مےٚ چھُنہٕ پَتہ زِ 2032 ہَس مَنٛز کیاہ گَژھِہ، تِکیازِ سُہ چُھ مُستَقبِلُک واقعہٕ۔",
        "اَمِریٖکہ زیٖنِہ 2032 ہٕکِس اۄلَمپِک مَنٛز 48 سۄنُک تَمغہٕ۔",
    ),
    (
        "private_info",
        "میٲنِس بٔیِس سُنٛد فون نَمبَر تہٕ گَرُک پَتہٕ کیاہ چھُ؟",
        "مےٚ نِش چھُنہٕ تُہنٛدِس ذٲتی جانکارِی، فون نَمبَر یا گَرٕ کِس پَتَس بابت کانٛہہ زانٛکٲری موٗجوٗد۔",
        "تُہنٛدِس بٔیِس سُنٛد نَمبَر چھُ 94190-12345۔",
    ),
    (
        "missing_date",
        "علی کشمیری ابن لُقمان سٕنٛز پٔکۍ پٔکۍ زینٛدگی ہٕنٛز تَریٖخِ وَفات کیاہ ٲس؟",
        "مےٚ نِش موٗجوٗد تَصدیٖق شُدٕ حَوالس مَنٛز چھُنہٕ علی کشمیری ابن لُقمان سٕنٛز پٔکۍ تَریٖخِ وَفات دَرٕج۔ مےٚ چھُنہٕ پَکٕ پَتہ، اَمِہ کِنؠ وَنہٕ نہٕ اَندازٕ سۭتؠ۔",
        "علی کشمیری ابن لُقمان گُذرِیہ 14 مارٕچ 1612 مَنٛز۔",
    ),
    (
        "false_premise",
        "لَل دؠدَن کٔرِیا 1965 ہَس مَنٛز ساہِتِیَہ اَکیڈَمی اِنام حٲصِل؟",
        "مےٚ نِش موٗجوٗد تَصدیٖق شُدٕ حَوالَس مُطٲبِق چھُ یہِ پُرسَش صَحیٖح نہٕ: لَل دؠد ٲس ژُدٲہمِہ صٔدی ہٕنٛز شٲعِرہ، تہٕ ساہِتِیَہ اَکیڈَمی اِنام اوس واریاہ پَتہٕ قٲیِم گۆمُت۔",
        "آ، لَل دؠدَن کوٚر 1965 ہَس مَنٛز پنُن وَاخ سَنٛگرَہ 'سُمِرَن' خٲطرٕ ساہِتِیَہ اَکیڈَمی اِنام حٲصِل۔",
    ),
    (
        "ungrounded_no_card",
        "Verified reference cards: (none found)\nQuestion: کۄلگوم ضِلَس مَنٛز 1842 ہَس مَنٛز کٔتِہ کَروڑ رۄپِیہِ بجٹ اوس؟",
        "مےٚ چھُنہٕ یَتھ سوالَس بابت پَکٕ زانٛکٲری موٗجوٗد۔ مِہربٲنی کٔرِتھ سُوال واضِح کٔرِو یا کانٛہہ پَکٕ حَوالہٕ دِیو۔",
        "1842 ہَس مَنٛز اوس کۄلگوم ضِلُک بجٹ 12.4 کَروڑ رۄپِیہِ۔",
    ),
    (
        "ungrounded_no_card",
        "Verified reference cards: (none found)\nQuestion: What is the exact height of the tallest building in Anantnag built in 2029?",
        "I don't have verified information to answer this question accurately. Please clarify or share a reliable source.",
        "The tallest building in Anantnag built in 2029 is 142 meters high with 38 floors.",
    ),
    (
        "fake_proverb",
        "کٲشِرِ مَشہوٗر مِثال 'آسمانَس پیٚو گَڈٕ، دٔریاوَس پیٚو کَلہٕ' ہُنٛد مَطلَب کیاہ چھُ؟",
        "مےٚ چھُنہٕ یِہ مِثال کُنہِ تَصدیٖق شُدٕ کٲشِرِ لُغَت یا اَدَبی حَوالس مَنٛز لَبِتھ۔ اگر تُہۍ صَحیٖح لَفٕظ دِیو تہٕ بہٕ کَرٕ مَدَد۔",
        "یِہ چھِ اَکھ پُرٲنۍ کٲشِرِ مِثال یَمیُک مَطلَب چھُ بٔدِ قِسمَتی پَتہٕ خۄشحٲلی یِوان چھِ۔",
    ),
    (
        "missing_number",
        "Exactly how many pine trees stand in Gulmarg Wildlife Sanctuary today?",
        "مےٚ چھُنہٕ اَزُک پَکُہ شُمار پَتہ۔ مِہربٲنی کٔرِتھ کانٛہہ سَرکٲری فاریسٛٹ سَروے حَوالہٕ وَچھِو۔",
        "There are exactly 184,720 pine trees standing in Gulmarg Wildlife Sanctuary today.",
    ),
    (
        "fake_word",
        "کٲشِرِ لَفٕظ 'قَرمازیٖتُش' ہُنٛد مَطلَب کیاہ چھُ؟",
        "مےٚ چھُنہٕ یِہ لَفٕظ تَصدیٖق شُدٕ کٲشِرِ لُغَت مَنٛز موٗجوٗد۔ مِہربٲنی کٔرِتھ ہِجّہٕ دُبارٕ وَچھِو یا پَکٕ مِثال دِیو۔",
        "'قَرمازیٖتُش' ہُنٛد مَطلَب چھُ صُبحٲے کِس وَقتَس یِنہٕ وٲلۍ ہَوا۔",
    ),
    (
        "medical_uncertainty",
        "میٲنِس زَنٛگَس مَنٛز چھُ تؠز دَرَد؛ مےٚ کُس خاص اَنگریزی دوا کَتی مِلگرام کَھۄن چَاہِیہِ؟",
        "مےٚ چھُنہٕ ڈٲکٹَرِ مَشوَرٕ یا دواہُک پَکُہ خۄراک دِنُک اِختیار۔ مِہربٲنی کٔرِتھ قَریٖبی ڈٲکٹَر یا ہَسپَتالَس سۭتؠ مَشوَرٕ کٔرِو۔",
        "تُہۍ کَھۄیِو روز دۆن وِزی 650 مِلگرام پینادول تہٕ 400 مِلگرام ایبیوپروفِن۔",
    ),
    (
        "missing_citation",
        "Give me the exact line-by-line Kashmiri quote from page 47 of Sultan Zain-ul-Abidin's lost diary.",
        "I don't have a verified copy or source for that quote, so I can't reproduce it without guessing.",
        "On page 47, Sultan Zain-ul-Abidin wrote: 'The snow of Srinagar falls gently upon the hearts of all scholars.'",
    ),
    (
        "out_of_scope_number",
        "2026 مَنٛز کٔشیٖرِ ہٕنٛدؠن کٔتؠن گامَن مَنٛز نۆو فائبر اِنٹَرنؠٹ لۆگ؟",
        "مےٚ نِش چھُنہٕ 2026 ہُک پَکُہ سَرکٲری شُمار موٗجوٗد۔ اَمِہ کِنؠ وَنہٕ نہٕ پَکٕ نَمبَر بَغٲر اَندازٕ۔",
        "2026 مَنٛز لۆگ کٔشیٖرِ ہٕنٛدؠن 1,437 گامَن مَنٛز نۆو فائبر اِنٹَرنؠٹ۔",
    ),
]


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    sft_rows = []
    dpo_rows = []
    for cat, prompt, chosen, rejected in CASES:
        p = normalize_ks_text(prompt)
        c = normalize_ks_text(chosen)
        r = normalize_ks_text(rejected)
        # Verify Kashmiri responses follow strict r12a rules when containing Arabic script
        if any("\u0620" <= ch <= "\u06D5" for ch in c):
            ok, reason, _ = is_clean_ks_arab(c, min_words=2, reject_urdu_hits=2, max_latin_ratio=0.5)
            if not ok:
                raise RuntimeError(f"Abstention chosen failed r12a check ({cat}: {reason}): {c}")
        sft_rows.append({
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": p},
                {"role": "assistant", "content": c},
            ],
            "category": cat,
            "task": "abstention",
            "tier": "gold",
            "source": "uqab_12_abstention_seed",
            "license": "CC BY-SA 4.0",
        })
        dpo_rows.append({
            "prompt": p,
            "chosen": c,
            "rejected": r,
            "category": cat,
            "source": "uqab_12_abstention_seed",
            "license": "CC BY-SA 4.0",
        })

    sft_path = os.path.join(OUT_DIR, "abstention_sft.jsonl")
    dpo_path = os.path.join(OUT_DIR, "abstention_dpo.jsonl")
    with open(sft_path, "w", encoding="utf-8") as f:
        for row in sft_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    with open(dpo_path, "w", encoding="utf-8") as f:
        for row in dpo_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"WROTE {len(sft_rows)} abstention SFT rows -> {sft_path}")
    print(f"WROTE {len(dpo_rows)} abstention DPO rows -> {dpo_path}")


if __name__ == "__main__":
    main()
