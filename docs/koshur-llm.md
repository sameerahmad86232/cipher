# Koshur Qwen3 — Kashmiri Conversational & Assistant LLM

Builds **`Sameer0313/koshur-qwen3-4b`** from **`Qwen/Qwen3-4B-Instruct-2507`** (Apache-2.0) using 4-bit QLoRA across three stages:

1. **Leak-Free Corpus Preparation (`scripts/prepare-koshur-llm-data.py`)**
   - **Local Cipher corpora (`training-data/`):** owner-approved En↔Ks pairs, native speaker grammar lessons (Perso-Arabic + Roman Kashmiri), OPUS approved + clean silver pairs, CoRIL Hindi→Kashmiri (`CC BY 4.0`), Kashmiri Wikipedia, and Pali-Wiki monolingual text. Unapproved machine drafts and `trainingEligible: false` Wade extracts are excluded.
   - **Hugging Face corpora (`--include-hf`):** `ai4bharat/sangraha` (`verified/kas`), `ai4bharat/IndicCorpV2` (`kas_Arab`), `wikimedia/wikipedia` (`20231101.ks`), `HuggingFaceFW/fineweb-2` (`kas_Arab`, train split), `GAASH-Lab/Bolbosh` (train/val transcripts), `ai4bharat/BPCC` (`kas_Arab`), plus English replay (`wikimedia/wikipedia` `20231101.en`, `yahma/alpaca-cleaned`) to prevent catastrophic forgetting.
   - **Strict Held-Out Isolation:** `opus-en-ks/evaluation-silver.jsonl`, `ud-kashmiri-zaan/evaluation.jsonl`, `user-reviewed-heldout-grammar.json`, and `openlanguagedata/flores_plus` (`dev` & `devtest`) are hashed and blocked from all training splits.
2. **Stage 1: Continued Pretraining (`--stage cpt`)** — Packed `1024`-token blocks, 4-bit NF4 QLoRA (`r=32, lora_alpha=64`), `lr=1e-4`.
3. **Stage 2: Conversational & Translation SFT (`--stage sft`)** — ChatML instruction tuning with prompt tokens masked (`-100`) so loss is computed only on assistant responses.
4. **Stage 3: Evaluation, Merge & GGUF Export (`--stage eval`, `--stage merge`)** — Benchmarks against base `Qwen3-4B-Instruct-2507` (`chrF++`, `BLEU`, and Kashmiri/Roman chat prompts), merges LoRA to FP16/BF16, quantizes `Q4_K_M` GGUF via `llama.cpp`, and uploads to Hugging Face.

## Quick Launch
- **Colab (T4 / L4 / A100):** [colab-koshur-llm.ipynb](https://colab.research.google.com/github/sameerahmad86232/cipher/blob/main/colab-koshur-llm.ipynb)
- **Kaggle GPU:** `python3 scripts/kaggle_api_runner.py push kaggle-koshur-llm`
