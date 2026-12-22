---
language:
- ks
language_bcp47:
- ks-Arab
license:
- cc-by-sa-4.0
pretty_name: Uqab 1.1 Kashmiri (Perso-Arabic Only)
size_categories:
- 10K<n<100K
task_categories:
- text-generation
- translation
- text2text-generation
tags:
- kashmiri
- koshur
- perso-arabic
- ks-arab
- nastaliq
- diacritics
- sft
- dpo
- cpt
- low-resource
configs:
- config_name: sft_gold
  data_files:
  - split: train
    path: data/sft_gold.jsonl
- config_name: sft_silver
  data_files:
  - split: train
    path: data/sft_silver.jsonl
- config_name: dpo
  data_files:
  - split: train
    path: data/dpo.jsonl
- config_name: cpt
  data_files:
  - split: train
    path: data/cpt.jsonl
- config_name: lexicon
  data_files:
  - split: train
    path: data/lexicon.jsonl
---

# Uqab 1.1 Kashmiri Dataset (Strictly Perso-Arabic / `ks-Arab`)

Clean, Unicode-canonicalized, strictly **Perso-Arabic script (`ks-Arab`)** Kashmiri dataset built by the **Uqab 1.1 Quality Gate & Data Factory** (`sameerahmad86232/cipher`), aligned with the [r12a Kashmiri Arabic orthography specification v32](https://r12a.github.io/scripts/arab/ks.html).

> **Script guarantee:** This release contains **zero Devanagari**, **zero Sharada**, **zero other Indic scripts**, **zero r12a-forbidden characters** (`ځ`, `ݬ`, `ࢡ`), and **zero unnormalized Arabic/Urdu substitution characters** (`ك`, `ي`, `ى`, `ه`, `ة`, `ۃ`, `ۓ`, detached `U+0653`, or non-Kashmiri `ں`) across all exported Kashmiri fields (and zero Devanagari/Sharada anywhere in prompts as well). Hindi-Devanagari source translation pairs (`coril_hi_ks`), Devanagari-script conversion pairs (`dev_to_ks_script`), and multiscript Devanagari/Sharada tables were intentionally **excluded** from this Perso-Arabic-only repo.

## Splits & Verified Purity Audit

| Config | File | Rows | Kashmiri Words | Avg Marks/Word | Devanagari | Sharada | Other Indic | r12a Forbidden | Non-KS Arabic/Urdu |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `sft_gold` | `data/sft_gold.jsonl` | 4,125 | 34,338 | 1.212 | 0 | 0 | 0 | 0 | 0 |
| `sft_silver` | `data/sft_silver.jsonl` | 3,822 | 147,400 | 0.753 | 0 | 0 | 0 | 0 | 0 |
| `dpo` | `data/dpo.jsonl` | 44 | 191 | 1.215 | 0 | 0 | 0 | 0 | 0 |
| `cpt` | `data/cpt.jsonl` | 27,673 | 590,110 | 0.873 | 0 | 0 | 0 | 0 | 0 |
| `lexicon` | `data/lexicon.jsonl` | 16,844 | 26,890 | 1.610 | 0 | 0 | 0 | 0 | 0 |

*(Note: in `dpo`, `chosen` responses are audited above as strictly pure Perso-Arabic Kashmiri; `rejected` responses intentionally contain Urdu drift, missing diacritics, wrong copulas, or script leakage so DPO penalizes them.)*

## Source Breakdown

- **`sft_gold`**: `opus_silver` (2,074), `en.wiktionary.org (CC BY-SA 4.0)` (878), `opus_approved` (693), `r12a/ks-examples.js (CC-BY)` (156), `combined_parallel` (155), `uqab11_targeted` (77), `approved_parallel` (76), `native_grammar_lessons` (13), `uqab11_multiturn` (3)
- **`sft_silver`**: `ks.wikipedia.org (CC BY-SA 4.0)` (1,365), `opus_silver` (1,206), `opus_approved` (1,159), `combined_parallel` (51), `approved_parallel` (33), `reusable_reviewed` (7), `native_grammar_lessons` (1)
- **`dpo`**: `hadith_corrections_owner_approved` (28), `uqab11_targeted` (16)
- **`cpt`**: `coril_hi_ks` (17,157), `opus_silver` (2,446), `pub_github.com` (1,945), `opus_approved` (1,852), `pub_openslr.org` (1,358), `ks.wikipedia.org (CC BY-SA 4.0)` (1,286), `pali_wiki_mono` (786), `pub_ks.wikipedia.org` (365), `indic_wiki_ks` (363), `combined_parallel` (79), `approved_parallel` (34), `reusable_reviewed` (2)
- **`lexicon`**: `server-data/lexicon.json` (15,374), `en.wiktionary.org (CC BY-SA 4.0)` (702), `ks.wiktionary.org (CC BY-SA 4.0)` (567), `r12a/ks-examples.js (CC-BY)` (201)

## Normalization & Filtering Pipeline

1. **Unicode canonicalization (`r12a` v32)**: Fixes presentation forms, `ك/ي/ى/ه/ۓ`, `ۆ→وٚ`, `ێ→یٚ`, `ٳ→اٟ`, `ٮ۪→ؠ`, stuttered marks, and applies NFC while preserving Kashmiri `ٲ`, `ٔ`, `ٕ`, `ٖ`, `ٗ`, `ٚ`, `ٟ`, `ؠ`, `ۄ`, `ےٚ`, `ؤ`, `أ`, `إ`, `ۂ`, and `ZWNJ` after coda `ؠ`/`ۍ`.
2. **Script & OCR Quality Gate**: Rejects Urdu/Devanagari/Sharada/Indic leakage, standalone invalid `ھ`, Urdu function-word drift, low diacritic density, placeholder text, markup/URLs, printf templates (`%s`, `%d`, `$1`), and repeated-token OCR garbage.
3. **Deduplication**: Exact + skeletal + capped-bucket SimHash/Jaccard deduplication within each split.
4. **Contamination blocking**: Strictly excludes exact/normalized overlap with `heldout_probes.jsonl`, `ud-kashmiri-zaan/evaluation.jsonl`, `opus-en-ks/evaluation-silver.jsonl`, and `user-reviewed-heldout-grammar.json`.

## Usage

```python
from datasets import load_dataset

sft_gold = load_dataset("Sameer0313/uqab-11-kashmiri-perso-arabic", "sft_gold", split="train")
sft_silver = load_dataset("Sameer0313/uqab-11-kashmiri-perso-arabic", "sft_silver", split="train")
dpo = load_dataset("Sameer0313/uqab-11-kashmiri-perso-arabic", "dpo", split="train")
cpt = load_dataset("Sameer0313/uqab-11-kashmiri-perso-arabic", "cpt", split="train")
lexicon = load_dataset("Sameer0313/uqab-11-kashmiri-perso-arabic", "lexicon", split="train")
```

## Provenance & Licensing

This curated compilation combines open Kashmiri sources — including Kashmiri Wikipedia (`CC BY-SA 4.0`), English & Kashmiri Wiktionary (`CC BY-SA 4.0`), r12a Kashmiri orthography examples (`CC-BY`), OPUS En–Ks parallel data, and owner-reviewed Cipher/Uqab Kashmiri grammar, vocabulary, and preference pairs. Downstream users must retain the original source attributions (`source` field) and respect `CC BY-SA 4.0` share-alike terms where applicable.
