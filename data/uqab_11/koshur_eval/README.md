---
language:
- ks
- en
language_bcp47:
- ks-Arab
license:
- cc-by-sa-4.0
pretty_name: Koshur-Eval v1.0 (Perso-Arabic Kashmiri)
size_categories:
- n<1K
task_categories:
- translation
- text-generation
- automatic-speech-recognition
tags:
- kashmiri
- koshur
- ks-arab
- perso-arabic
- benchmark
- evaluation
- diacritics
- low-resource
configs:
- config_name: en_to_ks_ud_zaan
  data_files:
  - split: test
    path: en_to_ks_ud_zaan.jsonl
- config_name: ks_to_en_ud_zaan
  data_files:
  - split: test
    path: ks_to_en_ud_zaan.jsonl
- config_name: en_to_ks_opus_eval
  data_files:
  - split: test
    path: en_to_ks_opus_eval.jsonl
- config_name: grammar_honorifics_culture
  data_files:
  - split: test
    path: grammar_honorifics_culture.jsonl
- config_name: diacritic_restoration
  data_files:
  - split: test
    path: diacritic_restoration.jsonl
- config_name: asr_wer_ref
  data_files:
  - split: test
    path: asr_wer_ref.jsonl
---

# Koshur-Eval v1.0 (Standardized Kashmiri Perso-Arabic Benchmark)

Leak-free evaluation suite designed to compare Kashmiri models (`uqab-0.1`, `uqab-1.1`, `it2-1b`, `nllb-3.3b`, `Whisper v7`) on identical held-out references using **r12a v32 Perso-Arabic Kashmiri (`ks-Arab`)** normalization — **0 Devanagari and 0 Sharada characters** across all task files.

## Benchmark Tasks

| Config / File | Samples | Metric(s) | Provenance |
| --- | ---: | --- | --- |
| `en_to_ks_ud_zaan.jsonl` | 179 | `chrF++`, `BLEU`, Script Purity, Marks/Word | `training-data/ud-kashmiri-zaan/evaluation.jsonl` (human-verified) |
| `ks_to_en_ud_zaan.jsonl` | 179 | `chrF++`, `BLEU` | `training-data/ud-kashmiri-zaan/evaluation.jsonl` (human-verified) |
| `en_to_ks_opus_eval.jsonl` | 194 | `chrF++`, `BLEU`, Script Purity, Marks/Word | QA-filtered held-out `training-data/opus-en-ks/evaluation-silver.jsonl` |
| `grammar_honorifics_culture.jsonl` | 35 | Probe Pass Rate, Script Purity, Marks/Word | `heldout_probes.jsonl` + `kashmiri_native_bench.jsonl` + `user-reviewed-heldout-grammar.json` |
| `diacritic_restoration.jsonl` | 179 | Word Exact, Mark P/R/F1, Skeleton Safety | Stripped -> vocalized `ud-kashmiri-zaan/evaluation.jsonl` |
| `asr_wer_ref.jsonl` | 179 | Canonical & Skeletal `WER` / `CER` | `ud-kashmiri-zaan/evaluation.jsonl` reference utterances (ready for Whisper v7) |

**Total task items:** **945** (disjoint from `Sameer0313/uqab-11-kashmiri-perso-arabic` training splits).

## Usage

```python
from datasets import load_dataset

en_ks = load_dataset("Sameer0313/koshur-eval-v1-ks-arab", "en_to_ks_ud_zaan", split="test")
diac = load_dataset("Sameer0313/koshur-eval-v1-ks-arab", "diacritic_restoration", split="test")
probes = load_dataset("Sameer0313/koshur-eval-v1-ks-arab", "grammar_honorifics_culture", split="test")
```

## Honesty Note

- Only **actually measured baselines** (local lexicon+bigram diacritizer and unvocalized baseline) are included in `baselines.json`. No external model scores (`uqab-0.1`, `it2-1b`, `nllb-3.3b`, `Whisper v7`) are fabricated — run `koshur_eval.py score` with each model's real predictions JSONL to populate the leaderboard.
