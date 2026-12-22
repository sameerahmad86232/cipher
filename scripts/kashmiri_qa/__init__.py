"""Reusable Kashmiri Quality Gate, Unicode Normalizer, Audit CLI, and Eval Harness.

Built for the Uqab 1.1 / 2.0 Kashmiri language data factory on branch
`data/uqab-11-quality-factory`. Works with zero external dependencies (Python
stdlib only) and optionally delegates to `KashmiriNormalizer` / `sacrebleu`
when installed.
"""

from .normalize import (
    KASHMIRI_COMBINING_MARKS,
    KASHMIRI_DISTINCTIVE_CHARS,
    canonicalize_kashmiri,
    count_diacritic_marks,
    strip_diacritics_for_dedup,
)
from .scorer import (
    Deduplicator,
    QualityConfig,
    QualityResult,
    assess_kashmiri_text,
    assess_lexicon_entry,
    assess_parallel_pair,
    assess_sft_record,
    compute_diacritic_density,
    detect_ocr_garbage,
    detect_script_purity,
    simhash64,
)

__all__ = [
    "KASHMIRI_COMBINING_MARKS",
    "KASHMIRI_DISTINCTIVE_CHARS",
    "canonicalize_kashmiri",
    "count_diacritic_marks",
    "strip_diacritics_for_dedup",
    "Deduplicator",
    "QualityConfig",
    "QualityResult",
    "assess_kashmiri_text",
    "assess_lexicon_entry",
    "assess_parallel_pair",
    "assess_sft_record",
    "compute_diacritic_density",
    "detect_ocr_garbage",
    "detect_script_purity",
    "simhash64",
]
