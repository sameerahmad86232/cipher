#!/usr/bin/env python3
"""Unified Perso-Arabic Kashmiri (ks-Arab) upstream text pipeline.

Accepts unvocalized Perso-Arabic Kashmiri or Romanized social-media Kashmiri and outputs
strictly canonical r12a v32 **Perso-Arabic Kashmiri (ks-Arab)** with skeleton-safe
short-vowel diacritic restoration — NO Devanagari or Sharada output.

Designed to sit directly upstream of:
  - `uqab-0.1` / `uqab-1.1` (LLM)
  - `it2-1b` / `nllb-3.3b` (Translation)
  - `IndicF5` (TTS pronunciation)
  - `Whisper v7` (transcript post-normalization for WER/CER)

Zero external dependencies (uses saved lexicon+bigram model at `data/uqab_11/kashmiri_diacritizer_lexicon.json`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.diacritizer import KashmiriDiacritizer
from scripts.kashmiri_qa.multiscript import detect_script, roman_to_perso_arabic
from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, count_diacritic_marks
from scripts.kashmiri_qa.scorer import QualityConfig, assess_kashmiri_text

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL_PATH = REPO_ROOT / "data" / "uqab_11" / "kashmiri_diacritizer_lexicon.json"

_DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")


class KashmiriTextPipeline:
    """Single-call Roman / unvocalized ks-Arab -> canonical vocalized Perso-Arabic Kashmiri."""

    def __init__(
        self,
        model_path: Path | None = DEFAULT_MODEL_PATH,
        strict_r12a: bool = False,
        restore_diacritics: bool = True,
        neural_backend: str = "none",
    ) -> None:
        self.strict_r12a = strict_r12a
        self.restore_diacritics = restore_diacritics
        self.neural_backend = neural_backend
        self.diacritizer: KashmiriDiacritizer | None = None
        if restore_diacritics:
            if model_path is not None and Path(model_path).exists():
                self.diacritizer = KashmiriDiacritizer.load(Path(model_path))
            else:
                d = KashmiriDiacritizer()
                d.load_default_repo_corpora()
                self.diacritizer = d

    def process(self, text: str) -> dict[str, Any]:
        raw = (text or "").strip()
        if not raw:
            return {
                "input": raw,
                "detected_script": "unknown",
                "output_script": "perso_arabic",
                "normalized": "",
                "vocalized": "",
                "output": "",
                "diacritics_added": 0,
                "marks_per_word": 0.0,
                "skeleton_safe": True,
                "qa_passed": False,
                "qa_tier": "reject",
                "qa_reasons": ["empty_text"],
                "qa_warnings": [],
            }

        src_script = detect_script(raw)
        if _DEV_SHRD_RE.search(raw):
            return {
                "input": raw,
                "detected_script": src_script,
                "output_script": "perso_arabic",
                "normalized": "",
                "vocalized": "",
                "output": "",
                "diacritics_added": 0,
                "marks_per_word": 0.0,
                "skeleton_safe": True,
                "qa_passed": False,
                "qa_tier": "reject",
                "qa_reasons": ["non_perso_arabic_indic_input_rejected"],
                "qa_warnings": [],
            }

        warnings: list[str] = []
        if src_script == "perso_arabic":
            norm_res = canonicalize_kashmiri(raw, strict_r12a=self.strict_r12a)
            arab = norm_res["normalized"]
            warnings.extend(norm_res["warnings"])
        elif src_script in ("roman", "latin"):
            conv = roman_to_perso_arabic(raw)
            arab_raw = conv if isinstance(conv, str) else conv.get("perso_arabic", "")
            norm_res = canonicalize_kashmiri(arab_raw, strict_r12a=self.strict_r12a)
            arab = norm_res["normalized"]
            warnings.extend(norm_res["warnings"])
        else:
            norm_res = canonicalize_kashmiri(raw, strict_r12a=self.strict_r12a)
            arab = norm_res["normalized"]
            warnings.extend(norm_res["warnings"])

        marks_before = count_diacritic_marks(arab)
        skeleton_safe = True
        vocalized = arab
        diac_engine = "none"

        if self.restore_diacritics and self.diacritizer is not None:
            res = self.diacritizer.restore(arab)
            vocalized = canonicalize_kashmiri(res["restored"], strict_r12a=self.strict_r12a)["normalized"]
            skeleton_safe = bool(res.get("skeleton_safe", True))
            diac_engine = str(res.get("backend", "lexicon_bigram"))

        marks_after = count_diacritic_marks(vocalized)
        qa = assess_kashmiri_text(vocalized, QualityConfig(min_words=1))

        return {
            "input": raw,
            "detected_script": src_script,
            "output_script": "perso_arabic",
            "normalized": arab,
            "vocalized": vocalized,
            "output": vocalized,
            "diacritic_engine": diac_engine,
            "marks_before": marks_before,
            "marks_after": marks_after,
            "diacritics_added": max(0, marks_after - marks_before),
            "marks_per_word": qa.metrics.get("marks_per_word", 0.0),
            "skeleton_safe": skeleton_safe,
            "qa_passed": qa.passed,
            "qa_tier": qa.tier,
            "qa_reasons": qa.reasons,
            "qa_warnings": warnings + qa.warnings,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", type=str, default=None, help="Single Roman or unvocalized ks-Arab text string")
    parser.add_argument("--input", type=Path, default=None, help="Input JSONL or plain-text file")
    parser.add_argument("--field", type=str, default="text", help="JSONL field containing Kashmiri text")
    parser.add_argument("--output", type=Path, default=None, help="Output JSONL path for batch mode")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH, help="Saved diacritizer lexicon JSON")
    parser.add_argument("--strict-r12a", action="store_true", help="Convert legacy U+065B->U+0652 and U+06CD->U+0620")
    parser.add_argument("--no-diacritize", action="store_true", help="Skip diacritic restoration (normalize only)")
    parser.add_argument("--plain", action="store_true", help="Print only the Perso-Arabic output string")
    args = parser.parse_args()

    pipe = KashmiriTextPipeline(
        model_path=args.model,
        strict_r12a=args.strict_r12a,
        restore_diacritics=not args.no_diacritize,
    )

    if args.text is not None:
        res = pipe.process(args.text)
        print(res["output"] if args.plain else json.dumps(res, ensure_ascii=False, indent=2))
        return

    if args.input is not None:
        out_rows: list[str] = []
        with args.input.open("r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                if args.input.suffix == ".jsonl":
                    obj = json.loads(s)
                    res = pipe.process(str(obj.get(args.field, "")))
                    obj["kashmiri_pipeline"] = res
                    out_rows.append(json.dumps(obj, ensure_ascii=False))
                else:
                    res = pipe.process(s)
                    out_rows.append(res["output"] if args.plain else json.dumps(res, ensure_ascii=False))
        payload = "\n".join(out_rows) + ("\n" if out_rows else "")
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(payload, encoding="utf-8")
            print(json.dumps({"processed": len(out_rows), "output": str(args.output)}, ensure_ascii=False))
        else:
            sys.stdout.write(payload)
        return

    for line in sys.stdin:
        s = line.strip()
        if not s:
            continue
        res = pipe.process(s)
        print(res["output"] if args.plain else json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
