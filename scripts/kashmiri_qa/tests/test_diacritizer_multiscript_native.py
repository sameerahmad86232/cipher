#!/usr/bin/env python3
"""Unit tests for diacritic restoration, 4-script normalization (incl. Unicode 17.0 Sharada),
Kashmiri-native benchmark scoring, tokenizer consistency, and Modal OCR guardrails."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.kashmiri_qa.diacritizer import KashmiriDiacritizer, skeleton_matches, strip_for_diacritization
from scripts.kashmiri_qa.eval_kashmiri_native import (
    KASHMIRI_NATIVE_BENCH,
    analyze_tokenizer_consistency,
    score_native_bench,
)
from scripts.kashmiri_qa.modal_nastaliq_ocr import _assert_safe_out
from scripts.kashmiri_qa.multiscript import (
    SHARADA_SUPPLEMENT_KASHMIRI_VOWELS,
    detect_script,
    devanagari_to_sharada,
    normalize_any_script,
    normalize_social_roman,
    perso_arabic_to_devanagari,
    perso_arabic_to_sharada,
    roman_to_perso_arabic,
    sharada_to_devanagari,
)


class DiacritizerTests(unittest.TestCase):
    def test_restores_marks_and_preserves_skeleton_and_existing(self) -> None:
        d = KashmiriDiacritizer()
        d.train_on_texts(["بہٕ چھُس ہمیشہٕ کِتاب پَران۔", "مےٚ پٔر کِتاب۔", "مےٚ پٔر راتھ کِتاب۔"], weight=3)
        res = d.restore("بہ چھس ہمیشہ کتاب پران۔")
        self.assertTrue(res["skeleton_safe"])
        self.assertIn("کِتاب", res["restored"])
        self.assertIn("پَران", res["restored"])
        self.assertGreater(res["marks_after"], res["marks_before"])

        # Existing marks must be preserved untouched
        partial = d.restore("بہٕ چھس کِتاب پران", preserve_existing=True)
        self.assertTrue(partial["skeleton_safe"])
        self.assertEqual(partial["stats"].get("preserved"), 2)

        # Bigram context disambiguates مےٚ پٔر vs bare پر
        amb = d.restore("مے پر کتاب")
        self.assertTrue(skeleton_matches("مے پر کتاب", amb["restored"]))
        self.assertIn("پٔر", amb["restored"])

        # Skeleton guard check
        self.assertTrue(skeleton_matches("کتاب", "کِتاب"))
        self.assertFalse(skeleton_matches("کتاب", "قَلم"))
        self.assertEqual(strip_for_diacritization("کِتاب"), "کتاب")


class MultiScriptTests(unittest.TestCase):
    def test_sharada_supplement_unicode17_roundtrip_is_lossless(self) -> None:
        # Test all 8 Unicode 17.0/18.0 Sharada Supplement Kashmiri vowel signs (U+11B60..U+11B67)
        for shrd_ch, deva_ch, label in SHARADA_SUPPLEMENT_KASHMIRI_VOWELS:
            word_deva = f"क{deva_ch}र"
            word_shrd = devanagari_to_sharada(word_deva)
            self.assertIn(shrd_ch, word_shrd, f"Missing {label} Sharada char")
            self.assertEqual(sharada_to_devanagari(word_shrd), word_deva, f"Round-trip failed for {label}")

        # Full Kashmiri independent & dependent vowel round-trip
        sample_deva = "कऻशुर ज़बान ॳख ॶस ऑस"
        shrd = devanagari_to_sharada(sample_deva)
        self.assertEqual(detect_script(shrd), "sharada")
        self.assertEqual(sharada_to_devanagari(shrd), sample_deva)

    def test_perso_arabic_to_deva_and_sharada(self) -> None:
        ks = "کٲشُر زَبان"
        deva = perso_arabic_to_devanagari(ks)
        shrd = perso_arabic_to_sharada(ks)
        self.assertEqual(detect_script(deva), "devanagari")
        self.assertEqual(detect_script(shrd), "sharada")
        self.assertEqual(sharada_to_devanagari(shrd), deva)

    def test_roman_social_media_normalization(self) -> None:
        noisy = "be chhuuus kashur kitaaaab paraaaan"
        self.assertEqual(normalize_social_roman(noisy), "be chhuus kashur kitaab paraan")
        conv = roman_to_perso_arabic("be chhus kashur kitaaaab paraaaan")
        self.assertEqual(conv["coverage_pct"], 100.0)
        self.assertIn("بہٕ", conv["perso_arabic"])
        self.assertIn("کٲشُر", conv["perso_arabic"])
        self.assertIn("کِتاب", conv["perso_arabic"])
        self.assertIn("پَران", conv["perso_arabic"])

    def test_script_detection_and_unified_api(self) -> None:
        self.assertEqual(detect_script("بہٕ چھُس ٹھیٖکھ"), "perso_arabic")
        self.assertEqual(detect_script("कऻशुर ज़बान"), "devanagari")
        self.assertEqual(detect_script("be chhus kitaab"), "roman")
        self.assertEqual(detect_script("بہٕ چھُس kitaab پَران"), "mixed")
        res = normalize_any_script("be chhus kashur", target_script="perso_arabic")
        self.assertEqual(res["source_script"], "roman")
        self.assertIn("کٲشُر", res["output"])


class NativeEvalAndGuardrailTests(unittest.TestCase):
    def test_native_bench_and_tokenizer_consistency(self) -> None:
        preds = {
            "ks-gram-01": "دُرُست جُملہٕ چھُ: «مےٚ لیوٚکھ راتھ اَکھ خَط۔»",
            "ks-cult-01": "لَل دؠد ہٕنٛزِ شٲعری چھِ «واخ» وَنان۔",
            "ks-hon-02": "تُہۍ کِتھ پٲٹھۍ چھِو؟",
        }
        subset = [item for item in KASHMIRI_NATIVE_BENCH if item["id"] in preds]
        res = score_native_bench(subset, preds)
        self.assertEqual(res["passed"], 3)
        self.assertEqual(res["accuracy_pct"], 100.0)

        tok_rep = analyze_tokenizer_consistency(["بہٕ چھُس کٲشُر کِتاب پَران۔"])
        self.assertEqual(tok_rep["nfc_stable_pct"], 100.0)
        self.assertGreaterEqual(tok_rep["marks_per_word"], 1.0)

    def test_modal_ocr_guardrail(self) -> None:
        _assert_safe_out("/vol/data/uqab_11/ocr_gpu/jkbose_01.jsonl")
        for bad in ("/vol/data/uqab_10/x", "/vol/outputs/uqab_10/y", "/vol/other/z"):
            with self.assertRaises(ValueError):
                _assert_safe_out(bad)


if __name__ == "__main__":
    unittest.main()
