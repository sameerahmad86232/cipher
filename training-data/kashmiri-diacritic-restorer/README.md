# Fine-tuned Kashmiri short-vowel restorer

This is a 3.3M-parameter character tagger adapted from the released
[`Aju360/kathe-r11-restorer`](https://huggingface.co/Aju360/kathe-r11-restorer)
checkpoint. It inserts only kasra, damma, and fatha in Perso-Arabic Kashmiri.
The browser app uses the ONNX export in `public/models/kashmiri-diacritic-restorer/`
after generated English→Kashmiri translations; reviewed translation-memory
matches are left as written.

## Fine-tuning data and result

The fine-tune uses 603 training and 82 held-out Kashmiri Wikipedia articles
(822/109 chunks), split by article and deduplicated on stripped text. Data is
the filtered subset in `../indic-wikipedia-kashmiri/`, licensed CC BY-SA 4.0.
No KATHE competition evaluation data or references were used.

On this held-out subset, micro-F1 increased from **0.4868** to **0.5630**
(precision 0.5155→0.6429, recall 0.4612→0.5008). This is evidence of improved
short-vowel tagging on held-out Wikipedia prose only; it does not establish
better translation accuracy or conversational quality. The adapted weights
are licensed CC BY-SA 4.0, with the upstream Apache-2.0 attribution retained;
see `LICENSE-FINETUNED-WEIGHTS.txt`, `UPSTREAM-LICENSE.txt`, and
`UPSTREAM-NOTICE.txt`.

## Reproduction

The Kaggle workflow is `../../kaggle-diacritic-restorer-finetune.ipynb`; its
training entry point is `../../scripts/finetune-kashmiri-diacritic-restorer.py`.
It downloads the public upstream checkpoint and uses the pinned upstream code
commit recorded in the notebook. Evaluation is by article, not random chunks.
The PyTorch checkpoint is `restorer_finetuned.pt`; browser inference uses the
fixed-length ONNX model in `public/models/` and the accompanying vocabulary.
