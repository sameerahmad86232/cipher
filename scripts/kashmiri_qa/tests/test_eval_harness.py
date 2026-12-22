#!/usr/bin/env python3
"""Unit tests for the Phase 3 held-out Kashmiri evaluation harness and Modal guardrails."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.kashmiri_qa.eval_harness import (
    compute_bleu_fallback,
    compute_chrfpp_fallback,
    score_kashmiri_outputs,
    score_probes,
    score_translation_metrics,
)
from scripts.kashmiri_qa.modal_audit_and_sync import _ensure_safe_target


class EvalHarnessTests(unittest.TestCase):
    def test_chrfpp_and_bleu_exact_vs_noisy(self) -> None:
        refs = ["بہٕ چھُس ہمیشہٕ کِتاب پَران۔", "سۄ چھےٚ سکوٗل گَژھان۔"]
        exact_m = score_translation_metrics(refs, refs)
        self.assertGreaterEqual(exact_m["chrf_pp"], 99.0)
        self.assertGreaterEqual(exact_m["bleu"], 99.0)

        noisy = ["میں کتاب پڑھ رہا ہوں۔", "وہ سکول جا رہی ہے۔"]
        noisy_m = score_translation_metrics(noisy, refs)
        self.assertLess(noisy_m["chrf_pp"], exact_m["chrf_pp"] - 50.0)
        self.assertLess(noisy_m["bleu"], 10.0)

    def test_output_quality_aggregation_flags_urdu_and_devanagari(self) -> None:
        outputs = [
            "بہٕ چھُس بِلکُل ٹھیٖکھ، شُکرِیا۔",
            "میرا نام احمد ہے اور میں کشمیر میں رہتا ہوں۔",
            "मैं कश्मीर में रहता हूँ।",
            "بےمطلب ناکام کتاب پران",
        ]
        summary = score_kashmiri_outputs(outputs)
        self.assertEqual(summary["count"], 4)
        self.assertAlmostEqual(summary["urdu_drift_rate_pct"], 25.0)
        self.assertAlmostEqual(summary["devanagari_leak_rate_pct"], 25.0)
        self.assertAlmostEqual(summary["zero_mark_rate_pct"], 75.0)
        self.assertAlmostEqual(summary["qa_pass_rate_pct"], 25.0)

    def test_probe_scoring_passes_clean_and_catches_forbidden(self) -> None:
        probes = [
            {
                "id": "p1",
                "category": "vocab",
                "expected_any": ["شُکرِیا"],
                "forbidden_any": ["شکریہ", "بہت شکریہ"],
            },
            {
                "id": "p2",
                "category": "copula",
                "expected_any": ["چھےٚ"],
                "forbidden_any": ["چھُس"],
            },
        ]
        preds_good = {"p1": "تُہُنٛد سؠٹھاہ شُکرِیا۔", "p2": "سۄ چھےٚ کِتاب پَران۔"}
        r_good = score_probes(probes, preds_good)
        self.assertEqual(r_good["passed"], 2)
        self.assertEqual(r_good["accuracy_pct"], 100.0)

        preds_bad = {"p1": "بہت شکریہ", "p2": "سۄ چھُس کِتاب پَران۔"}
        r_bad = score_probes(probes, preds_bad)
        self.assertEqual(r_bad["passed"], 0)
        self.assertEqual(r_bad["accuracy_pct"], 0.0)

    def test_modal_guardrail_blocks_uqab10_paths(self) -> None:
        _ensure_safe_target("data/uqab_11")
        _ensure_safe_target("data/uqab_11/targeted_sft.jsonl")
        for forbidden in ("data/uqab_10", "data/uqab_10/x.jsonl", "outputs/uqab_10/y", "data/other"):
            with self.assertRaises(ValueError):
                _ensure_safe_target(forbidden)


if __name__ == "__main__":
    unittest.main()
