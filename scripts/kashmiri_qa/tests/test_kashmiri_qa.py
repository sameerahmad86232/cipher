#!/usr/bin/env python3
"""Unit tests for the Kashmiri Quality Gate & Unicode normalizer."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.kashmiri_qa import (
    Deduplicator,
    QualityConfig,
    assess_kashmiri_text,
    assess_lexicon_entry,
    assess_parallel_pair,
    canonicalize_kashmiri,
    compute_diacritic_density,
    detect_ocr_garbage,
    detect_script_purity,
    strip_diacritics_for_dedup,
)


class NormalizerTests(unittest.TestCase):
    def test_preserves_standard_kashmiri_vowels_and_letters(self) -> None:
        samples = [
            "مےٚ پٔر راتھ کِتاب۔",
            "بہٕ چھُس ہمیشہٕ کِتاب پَران۔",
            "کٲشُر زَبان چھےٚ اَکھ شیٖریٖن زَبان۔",
            "سۄ چھےٚ سکوٗل گَژھان۔",
            "تُہۍ کِتھ پٲٹھۍ چھِو؟",
            "اَسۍ چھِ پْرَتھ دۄہ منٛز کٲم کَران۔",
            "تٔمۍ دِیُت مؠون خَط۔",
        ]
        for s in samples:
            res = canonicalize_kashmiri(s)
            self.assertEqual(res["normalized"], s, f"Unexpected change for: {s!r}")
            self.assertEqual(res["warnings"], [])
            self.assertEqual(res["marks_before"], res["marks_after"])

    def test_canonicalizes_variants_and_ocr_sequences_idempotently(self) -> None:
        cases = [
            ("كِتاب يہِ", "کِتاب یِہ"),
            ("پٮ۪ٹھ", "پؠٹھ"),
            ("منْز", "منْز"),  # r12a v32: U+0652 preserved, NOT rewritten to U+065B
            ("مےۓ", "مےےٚ"),
            ("کََتاب", "کَتاب"),
            ("١٢٣ ، کِتاب .", "123، کِتاب۔"),
            ("مَن\u200cٛز", "مَنٛز"),
            ("ﺏ", "ب"),
            ("دۆیم", "دوٚیم"),  # Kurdish ۆ -> وٚ
            ("بێنہِ", "بیٚنہِ"),  # Kurdish ێ -> یٚ
            ("ٳر", "اٟر"),  # Deprecated ٳ -> اٟ
            ("ۂسؠ\u200cتِنؠ", "ۂسؠ\u200cتِنؠ"),  # ZWNJ preserved after coda ؠ
        ]
        self.assertEqual(canonicalize_kashmiri("پٮ۪ٹھ")["normalized"], "پؠٹھ")
        self.assertEqual(canonicalize_kashmiri("منْز")["normalized"], "منْز")
        self.assertEqual(canonicalize_kashmiri("کََتاب")["normalized"], "کَتاب")
        self.assertEqual(canonicalize_kashmiri("١٢٣ ، کِتاب .")["normalized"], "123، کِتاب۔")
        self.assertEqual(canonicalize_kashmiri("مَن\u200cٛز")["normalized"], "مَنٛز")
        self.assertEqual(canonicalize_kashmiri("ﺏ")["normalized"], "ب")
        self.assertEqual(canonicalize_kashmiri("كِتاب")["normalized"], "کِتاب")
        self.assertEqual(canonicalize_kashmiri("دۆیم")["normalized"], "دوٚیم")
        self.assertEqual(canonicalize_kashmiri("بێنہِ")["normalized"], "بیٚنہِ")
        self.assertEqual(canonicalize_kashmiri("ٳر")["normalized"], "اٟر")
        self.assertEqual(canonicalize_kashmiri("ۂسؠ\u200cتِنؠ")["normalized"], "ۂسؠ\u200cتِنؠ")
        # strict_r12a=True converts legacy U+065B -> U+0652 and U+06CD -> U+0620
        strict = canonicalize_kashmiri("تُہۍ مَنٛز", strict_r12a=True)
        self.assertEqual(strict["normalized"], "تُہؠ مَنْز")
        for raw, _ in cases:
            once = canonicalize_kashmiri(raw)["normalized"]
            twice = canonicalize_kashmiri(once)["normalized"]
            self.assertEqual(once, twice, f"Not idempotent for {raw!r}: {once!r} vs {twice!r}")

    def test_counts_kashmiri_nfc_alef_hamza_and_precomposed_vowels(self) -> None:
        # 'أ' (ا+ٔ), 'ٲ', 'ؤ' (و+ٔ), 'ۂ' (ہ+ٔ) are valid precomposed Kashmiri vowel letters per r12a v32.
        d = compute_diacritic_density("أمِہ کٲشُر لۄکُٹ ۂسؠ")
        self.assertGreaterEqual(d["diacritic_marks"], 8)
        self.assertGreater(d["marks_per_word"], 1.5)


class QualityGateTests(unittest.TestCase):
    def test_clean_kashmiri_with_aspirates_passes_gold(self) -> None:
        gold_samples = [
            "اَلسَلامُ عَلَیکُم، تُہۍ کِتھ پٲٹھۍ چھِو؟",
            "بہٕ چھُس بِلکُل ٹھیٖکھ، شُکرِیا۔",
            "سۄ چھےٚ ہمیشہٕ کِتاب پَران۔",
            "اَسۍ چھِ پْرَتھ دۄہ سکوٗل گَژھان۔",
            "تُہُنٛد ناو کیا چھُ؟",
        ]
        for s in gold_samples:
            res = assess_kashmiri_text(s)
            self.assertTrue(res.passed, f"Expected pass for {s!r}, got reasons={res.reasons} warnings={res.warnings}")
            self.assertEqual(res.tier, "gold", f"Expected gold for {s!r}, got {res.tier} (mpw={res.metrics['marks_per_word']})")
            self.assertEqual(res.metrics["bad_do_chashmi_heh"], 0)
        short_valid = assess_kashmiri_text("مےٚ لیوٚکھ خَط راتھ۔")
        self.assertTrue(short_valid.passed)
        self.assertIn(short_valid.tier, ("gold", "silver"))

    def test_valid_aspirates_and_bare_ye_not_falsely_flagged(self) -> None:
        text = "کٲنسہِ بے گُناہ شَخصَس پؠٹھ مَہ لَگٲوِو اِلزام۔"
        res = assess_kashmiri_text(text)
        self.assertTrue(res.passed, f"False rejection: {res.reasons}")
        self.assertNotIn("urdu_specific_chars", res.reasons)
        self.assertNotIn("urdu_function_word_drift", res.reasons)

    def test_r12a_v32_valid_heh_hamza_and_forbidden_chars(self) -> None:
        # r12a v32: ۂ (U+06C2) is valid Kashmiri /hə/, and اٟں ("yeah") is valid final ghunna.
        valid_heh = assess_kashmiri_text("ییٚلہِ اَختابہٕ کھٔسِتھ ۂسؠ ہُشار گٔے")
        self.assertTrue(valid_heh.passed, f"False rejection of valid ۂ: {valid_heh.reasons}")
        self.assertNotIn("urdu_specific_chars", valid_heh.reasons)
        valid_ghunna = assess_kashmiri_text("اٟں تہٕ بہٕ چھُس ٹھیٖکھ۔")
        self.assertTrue(valid_ghunna.passed, f"False rejection of اٟں: {valid_ghunna.reasons}")

        # r12a v32: ځ (Pashto), ݬ (Ormuri), ࢡ (Fulfulde) are explicitly forbidden.
        for bad in ("ځَر کِتاب پَران", "ݬار کِتاب پَران", "ࢡار کِتاب پَران"):
            res = assess_kashmiri_text(bad)
            self.assertFalse(res.passed, f"Expected reject for {bad!r}")
            self.assertIn("r12a_forbidden_chars", res.reasons)

    def test_urdu_function_word_drift_rejected(self) -> None:
        urdu = "میرا نام احمد ہے اور میں کشمیر میں رہتا ہوں۔"
        res = assess_kashmiri_text(urdu)
        self.assertFalse(res.passed)
        self.assertIn("urdu_function_word_drift", res.reasons)

        # Also catch Urdu spelling شکریہ + آپ + ہے
        urdu2 = "آپ کا بہت شکریہ ہے، میں نہیں آ سکتا۔"
        res2 = assess_kashmiri_text(urdu2)
        self.assertFalse(res2.passed)
        self.assertIn("urdu_function_word_drift", res2.reasons)

    def test_urdu_specific_chars_rejected(self) -> None:
        # Non-allowlisted noon ghunna ں and Arabic teh marbuta ة / Urdu ۃ
        for bad in ("پوںتھ مَنٛز کِتاب", "حَیاةُک کِتاب", "اَمنۃ مَنٛز کِتاب"):
            res = assess_kashmiri_text(bad)
            self.assertFalse(res.passed, f"Expected reject for {bad!r}")
            self.assertIn("urdu_specific_chars", res.reasons)

    def test_sharada_and_detached_maddah_rejected_but_nfd_alef_maddah_passes(self) -> None:
        shrd = assess_kashmiri_text("بہٕ چھُس 𑆑𑆳𑆯𑆶𑆫 کِتاب پَران۔")
        self.assertFalse(shrd.passed)
        self.assertIn("other_indic_leakage", shrd.reasons)

        detached = assess_kashmiri_text("مٓخسوٗص کِتاب پَران۔")
        self.assertFalse(detached.passed)
        self.assertIn("urdu_specific_chars", detached.reasons)

        nfd_aa = assess_kashmiri_text("ا\u0653ب مَنٛز کِتاب چھےٚ۔")
        self.assertTrue(nfd_aa.passed, f"Valid NFD alef+maddah falsely rejected: {nfd_aa.reasons}")

    def test_standalone_do_chashmi_heh_flagged(self) -> None:
        purity = detect_script_purity("ھار ھان کِتاب")
        self.assertEqual(purity["bad_do_chashmi_heh"], 2)
        res = assess_kashmiri_text("ھار ھان کِتاب")
        self.assertFalse(res.passed)
        self.assertIn("invalid_do_chashmi_heh", res.reasons)

    def test_devanagari_drift_rejected(self) -> None:
        pure_dev = "मैं कश्मीर में रहता हूँ।"
        res1 = assess_kashmiri_text(pure_dev)
        self.assertFalse(res1.passed)
        self.assertIn("devanagari_leakage", res1.reasons)

        mixed = "بہٕ چھُس कश्मीरी کِتاب پَران۔"
        res2 = assess_kashmiri_text(mixed)
        self.assertFalse(res2.passed)
        self.assertIn("devanagari_leakage", res2.reasons)

    def test_missing_diacritics_rejected(self) -> None:
        zero = "بےمطلب ناکام کتاب پڑھان چھس"
        res0 = assess_kashmiri_text(zero)
        self.assertFalse(res0.passed)
        self.assertIn("zero_diacritics", res0.reasons)

        severe = "می چھنه پے تہ یِہ کتاب اچھی چھے"
        res1 = assess_kashmiri_text(severe)
        self.assertFalse(res1.passed)
        self.assertTrue("severe_missing_diacritics" in res1.reasons or "urdu_function_word_drift" in res1.reasons)

    def test_ocr_noise_and_lexicon_entries(self) -> None:
        self.assertTrue(detect_ocr_garbage("---")["is_garbage"])
        self.assertIn("punctuation_only", detect_ocr_garbage("....")["flags"])
        self.assertIn("markup_or_url", detect_ocr_garbage("کِتاب https://example.com پَران")["flags"])
        self.assertIn("repeated_char_run", detect_ocr_garbage("کِتاااااب")["flags"])
        self.assertIn("glued_script_or_digit_in_word", detect_ocr_garbage("کِت1ب پَران")["flags"])
        self.assertIn("orphaned_combining_mark", detect_ocr_garbage(" \u064eکتاب")["flags"])

        # Real noisy lexicon entries from server-data/lexicon.json
        bad_entries = [
            {"k": "---", "e": "civic"},
            {"k": "abadī", "e": "forever"},
            {"k": "पेठॅ कनि", "e": "above"},
            {"k": "لایقِہ کار ،قٲبِل", "e": "able"},
            {"k": "یں", "e": "OCR vocabulary word (English definition not supplied by the source)"},
            {"k": "لاہور", "e": "alternative spelling of لوہوٗر (lōhūr, “Lahore”)"},
            {"k": "چالاک", "e": "clever"},
        ]
        for entry in bad_entries:
            res = assess_lexicon_entry(entry)
            self.assertFalse(res.passed, f"Expected lexicon reject for {entry!r}")

        good_entry = {"k": "شُکرِیا", "e": "thanks"}
        res_good = assess_lexicon_entry(good_entry)
        self.assertTrue(res_good.passed, f"Expected lexicon pass for {good_entry!r}, got {res_good.reasons}")

    def test_parallel_pair_truncation_rejected(self) -> None:
        en = "In this way the electricity department used to cut power for an hour morning and evening."
        ks_trunc = "رِیاسَتہٕ منٛز مَحکمہٕ بِجلی"
        res = assess_parallel_pair(en, ks_trunc)
        self.assertFalse(res.passed)
        self.assertIn("truncated_target_length_ratio", res.reasons)

        res_ok = assess_parallel_pair("She reads books regularly.", "سۄ چھےٚ ہمیشہٕ کِتاب پَران۔")
        self.assertTrue(res_ok.passed, f"Unexpected reject: {res_ok.reasons}")

    def test_exact_skeletal_and_near_deduplication(self) -> None:
        dedup = Deduplicator(max_hamming=6, min_jaccard=0.80, min_tokens_for_near_dup=4)
        base = "بہٕ چھُس پْرَتھ دۄہ صُبحَس کٲشِرؠ کِتاب پَران۔"
        self.assertIsNone(dedup.add(base))
        # Exact match
        self.assertEqual(dedup.add(base), "exact")
        # Diacritic-stripped skeletal match (preserving ؠ->ی mapping and ignoring ۔)
        no_marks = "بہ چھس پرتھ دوہ صبحس کاشری کتاب پران"
        self.assertEqual(strip_diacritics_for_dedup(base), strip_diacritics_for_dedup(no_marks))
        self.assertEqual(dedup.add(no_marks), "skeletal")
        # Lightly edited near-duplicate (added one word / punctuation shift)
        near = "بہٕ چھُس پْرَتھ دۄہ صُبحَس کٲشِرؠ کِتاب پَران تہٕ۔"
        self.assertEqual(dedup.add(near), "near")
        # Distinct sentence kept
        other = "تُہۍ کُس چھِو تہٕ کِیا مَدَتھ ہیٚکِو کٔرِتھ؟"
        self.assertIsNone(dedup.add(other))


if __name__ == "__main__":
    unittest.main()
