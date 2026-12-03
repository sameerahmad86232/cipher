# English–Kashmiri data integration

The website's existing translator is **not** replaced by this pipeline. Neural
training needs a CUDA runtime and model evaluation before deployment. No model
weights or gated corpora are committed to this repository.

| Resource | Treatment | Access/license check |
| --- | --- | --- |
| AI4Bharat BPCC `kas_Arab.tsv` | Preferred next English→Kashmiri source after access | Dataset card says BPCC-Mined, existing seed corpora (NLLB-Seed/ILCI/MASSIVE), and BPCC-BT are CC0; newly added BPCC-H-Wiki and BPCC-H-Daily and IN22 are CC BY 4.0. The current Hugging Face repo requires accepting access terms; an unauthenticated download returned HTTP 401. Select a known config/component and preserve its license per row. |
| SMUQamar 30K | Permission-gated; do not add to distributable/commercial training | Gated; CC BY-NC-SA 4.0; dataset card asks tool/derivative builders to contact authors. Obtain written permission and review terms first. |
| SMUQamar 270K | Permission-gated; do not add to distributable/commercial training | Gated; CC BY-NC-SA 4.0; overlaps 30K. Obtain written permission and deduplicate if authorized. |
| FLORES-200 `kas_Arab-eng_Latn` | Evaluation only | Gated on Hugging Face; CC BY-SA 4.0. |
| FLORES+ | Evaluation only | Gated; CC BY-SA 4.0. |
| Omarrran 49K | Excluded pending written permission | Dataset card has non-commercial and derivative-sharing restrictions despite a repository Apache-2.0 badge; treat the more specific card terms as controlling. |
| Omarrran 1M synthetic | Excluded | Gated; license unspecified in current metadata. Quality also unverified. |
| UD Kashmiri-Zaan | Small evaluation/grammar diagnostic corpus | 180 sentences with English translations and manual annotations; CC BY-SA 4.0. Downloaded, pinned, and stored under `training-data/ud-kashmiri-zaan/`; evaluation-only. |
| Indic Wikipedia Kashmiri subset | Monolingual reading/fluency resource only | 685 filtered article introductions, 33,691 words; CC BY-SA 4.0 with article URLs retained. Stored under `training-data/indic-wikipedia-kashmiri/`; not parallel translation data. |
| Kaeshir English–Kashmiri lexical database | Potential dictionary/terminology resource | Review repository LICENSE and underlying source rights before importing; lexical entries are not sentence-parallel data. |

## Books and monolingual reading material

`scripts/public-books-manifest.json` already lists Aagarnamah (CC BY 4.0),
An Advance Course in Kashmiri (CC BY-NC 4.0), and Wade's 1888 grammar (public
domain reference). The Aagarnamah OCR sample is noisy and identified as Urdu;
do not use it as gold text without Kashmiri OCR correction and human review.
Wade is a historical romanized grammar, not modern Perso-Arabic parallel data.

Kashmir Cultural Trust lists useful primers, readers, dictionaries, and grammar
books, but its library page does not grant a general text-reuse license. Treat
these as permission candidates: obtain author/publisher permission before OCR,
training, or redistribution. Free access to a book is not training permission.
Keep reading-only text and OCR drafts out of the approved parallel corpus.
See [the resource and rights audit](../docs/kashmiri-translation-resource-audit.md).

The source metadata above was checked on 2026-12-03. The BPCC license matrix
comes from its [dataset card](https://huggingface.co/datasets/ai4bharat/BPCC).
Pass `--bpcc-component BPCC-H-Daily --bpcc-license "CC BY 4.0"` (or the exact
approved component and license) when preparing a single-component local file.
Do not use this command for an aggregate file unless it carries row-level
component/licence metadata. Recheck the metadata before each
commercial use or publication; open viewing does not itself grant redistribution.

After separately obtaining approved files, run `python scripts/prepare-kashmiri-parallel.py
--bpcc path/to/kas_Arab.tsv --bpcc-component BPCC-H-Daily --bpcc-license "CC BY 4.0"
--qamar30 path/to/30k --qamar270 path/to/270k --allow-noncommercial
--flores path/to/flores.tsv`. Qamar directories should
contain aligned `English.txt` and `Kashmiri.txt`; the FLORES TSV requires
`sentence_eng_Latn` and `sentence_kas_Arab` columns. You may omit unavailable
sources. Outputs default to ignored `training-data/prepared-parallel/`.

On a CUDA machine, set `PREPARED_PARALLEL_DIR=training-data/prepared-parallel`
when running `python scripts/finetune-nllb-quality-staged.py`. This is a
research workflow, not evidence of a trained or deployed model. Validate
chrF/BLEU and human-rated Kashmiri quality before using any adapter live.
