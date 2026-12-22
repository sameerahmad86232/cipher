#!/usr/bin/env python3
"""Safe Modal GPU Nastaliq OCR pipeline skeleton for Kashmiri PDFs.

Targets cataloged high-value scanned PDFs (JKBOSE Dec 2026 Class I-X textbooks,
CC0 JK Cultural Academy dictionaries, Modern Kashmiri Grammar 2006, Wade 1888,
Grierson 1932) WITHOUT using garbled Archive.org DjVu OCR.

GUARDRAILS:
- Uses a NEW isolated Modal app name (`uqab-11-nastaliq-ocr`) — NEVER touches
  `uqab-10-qwen35-9b` (`ap-fKRSPfhbVXcuK160v1DHPM`).
- Writes strictly under `uqab-llm-vol/data/uqab_11/ocr_gpu/` — NEVER touches
  `data/uqab_10/` or `outputs/uqab_10/`.
- Passes every OCR'd page through:
    1. Kashmiri canonicalization (`r12a v32`)
    2. Diacritic restoration (repo `restorer_finetuned.pt` OR `Omarrran/koshur-diacritizer-byt5-small`
       with strict skeleton-preservation guard)
    3. Phase 1 Quality Gate (`scripts/kashmiri_qa/scorer.py`)
"""

from __future__ import annotations

import json
from pathlib import Path

APP_NAME = "uqab-11-nastaliq-ocr"
VOLUME_NAME = "uqab-llm-vol"
ALLOWED_OUT_PREFIX = "/vol/data/uqab_11/ocr_gpu"

CATALOG_SOURCES = [
    {"id": "jkbose_class_1_10", "url": "https://jkbose.jk.gov.in/pages/ebooks.html", "license": "JKBOSE educational"},
    {"id": "jkca_urdu_ks_vol1", "url": "https://archive.org/details/SeSx_urdu-kashmiri-dictionary-vol-1-jk-culture-academy", "license": "CC0 1.0"},
    {"id": "jkca_urdu_ks_vol2", "url": "https://archive.org/details/EKmd_urdu-kashmiri-dictionary-vol-2-be-pe-jk-culture-academy", "license": "CC0 1.0"},
    {"id": "jkca_ks_dict_part3", "url": "https://archive.org/details/KashmiriDictionaryPartIIIJKCulturalAcademy", "license": "CC0 1.0"},
    {"id": "koul_wali_2006", "url": "https://archive.org/details/218-kashmiri", "license": "research/check terms"},
    {"id": "wade_1888", "url": "https://archive.org/details/agrammarkashmrl00wadegoog", "license": "Public Domain"},
    {"id": "grierson_1932", "url": "https://archive.org/details/in.ernet.dli.2015.24175", "license": "Public Domain"},
]


def _assert_safe_out(path: str) -> None:
    if "uqab_10" in path or not path.startswith(ALLOWED_OUT_PREFIX):
        raise ValueError(f"GUARDRAIL VIOLATION: refusing output path {path!r}")


def build_ocr_plan_json() -> str:
    return json.dumps(
        {
            "modal_app": APP_NAME,
            "volume": VOLUME_NAME,
            "output_dir": ALLOWED_OUT_PREFIX,
            "pipeline_stages": [
                "1. Render PDF pages at 300 DPI via pdf2image / poppler",
                "2. Run GPU Nastaliq VLM OCR (e.g. Qwen2.5-VL / GOT-OCR / fine-tuned Kashmiri TrOCR)",
                "3. Canonicalize Unicode per r12a v32 (`scripts/kashmiri_qa/normalize.py`)",
                "4. Restore dropped vowels using `Omarrran/koshur-diacritizer-byt5-small` + skeleton-safety guard",
                "5. Filter with Phase 1 Quality Gate (`scripts/kashmiri_qa/scorer.py`) — require gold/silver tier",
                "6. Spot-check random 5% sample by native Kashmiri speaker before SFT promotion",
            ],
            "catalog_sources": CATALOG_SOURCES,
        },
        ensure_ascii=False,
        indent=2,
    )


if __name__ == "__main__":
    print(build_ocr_plan_json())
