# Kashmiri Quality Gate & Uqab 1.1 Data Factory (`scripts/kashmiri_qa/`)

Reusable, zero-external-dependency Python package built on branch `data/uqab-11-quality-factory`.
Optionally integrates with `KashmiriNormalizer` and `sacrebleu` when installed.

## Guardrails
- **Never** modifies or stops Modal app `uqab-10-qwen35-9b` (`ap-fKRSPfhbVXcuK160v1DHPM`).
- **Never** writes to `data/uqab_10/` or `outputs/uqab_10/` on `uqab-llm-vol`.
- All new Modal outputs go strictly under `data/uqab_11/`.

## Modules
- `normalize.py`: Kashmiri Perso-Arabic Unicode canonicalizer aligned with [r12a Kashmiri (Arabic) orthography notes v32](https://r12a.github.io/scripts/arab/ks.html) (`ٲ`, `ٔ`, `ٕ`, `ٖ`, `ٗ`, `ٚ`, `ٟ`, `ؠ`, `ۄ`, `ےٚ`, `أ`, `إ`, `ؤ`, `ۂ`; fixes `ۆ→وٚ`, `ێ→یٚ`, `ٳ→اٟ`, `ٮ۪→ؠ`, `ك/ي/ى/ه/ۓ`; preserves `ZWNJ` after coda `ؠ`; preserves both `U+0652` jazm and legacy `U+065B` by default with `strict_r12a=True` converting `U+065B→U+0652` and `U+06CD→U+0620`), mark-loss guard, and exact/skeletal dedup fingerprinting.
- `scorer.py`: Diacritic density (`marks/word`), script purity (Devanagari/Urdu-drift checker preserving Kashmiri aspirates `پھ/تھ/ٹھ/چھ/کھ/ژھ`, valid `ۂ`/`ؤ`/`اٟں`, and flagging r12a-forbidden `ځ`/`ݬ`/`ࢡ`), OCR garbage detector (tuned on `server-data/lexicon.json` noise), parallel length-ratio check, and capped-bucket SimHash + token-anchor Jaccard deduplicator.
- `audit.py`: CLI auditing local repo datasets (or any JSONL/TSV/lexicon JSON) and producing JSON + Markdown reports.
- `build_uqab11_data.py`: Leak-free Uqab 1.1 corpus builder generating tiered `gold_sft.jsonl`, `silver_sft.jsonl`, `targeted_sft.jsonl`, `dpo_pairs.jsonl`, `cpt_clean.jsonl`, `clean_lexicon.jsonl`, and disjoint `heldout_probes.jsonl`.
- `eval_harness.py`: Phase 3 held-out eval scoring script purity, diacritic density, vocab/copula/grammar/honesty probes, and `FLORES+ dev` / `devtest` (`chrF++`, `BLEU`).
- `modal_audit_and_sync.py`: Guardrail-enforced Modal CLI wrapper for read-only audit of `uqab-llm-vol/data/{kaeshur_quran,kaeshir_dictionary,koshur_kalaam,uqab_02}` and safe uploads to `uqab-llm-vol/data/uqab_11/`.

## Quick Commands
```bash
# Run unit tests
python3 -m unittest discover -s scripts/kashmiri_qa/tests -v

# Audit all local repo Kashmiri corpora
python3 scripts/kashmiri_qa/audit.py --output-json data/uqab_11/audit_report.json --output-md data/uqab_11/AUDIT_REPORT.md

# Build clean Uqab 1.1 splits (pass --flores-dev/--flores-devtest when available)
python3 scripts/kashmiri_qa/build_uqab11_data.py --out-dir data/uqab_11

# Score model predictions
python3 scripts/kashmiri_qa/eval_harness.py \
  --probes data/uqab_11/heldout_probes.jsonl \
  --probe-preds /path/to/probe_preds.jsonl \
  --flores-devtest-refs /path/to/flores_devtest_kas_Arab.jsonl \
  --flores-devtest-preds /path/to/flores_devtest_preds.jsonl \
  --output data/uqab_11/eval_report.json

# On a Modal-authenticated machine: read-only audit & safe upload
python3 scripts/kashmiri_qa/modal_audit_and_sync.py audit
python3 scripts/kashmiri_qa/modal_audit_and_sync.py sync --local-dir data/uqab_11 --dry-run
```
