#!/usr/bin/env python3
"""Train a Cipher-specific QLoRA adapter from the public Koshur Sarvam model.

Training uses only licensed OPUS English–Kashmiri silver pairs and the locally
owner-approved pair subset. The base model's GPL-3.0 and Gemma terms continue
to govern resulting weights; the output adapter is not an MIT model release.
"""
import hashlib
import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path

import torch
from datasets import Dataset
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
from transformers import (AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig,
                          Trainer, TrainingArguments, DataCollatorForSeq2Seq)
from huggingface_hub import snapshot_download
import sacrebleu

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("CIPHER_DATA_DIR", ROOT / "training-data"))
OUT = Path(os.getenv("OUTPUT_DIR", "/kaggle/working/cipher-koshur-sarvam"))
MODEL_ID = os.getenv("BASE_MODEL", "Jibby1729/Koshur-Sarvam-4B")
SEED = 2603
EVAL_MAX = int(os.getenv("EVAL_MAX", "64"))

if not torch.cuda.is_available():
    raise SystemExit("CUDA GPU required; no training was started.")
if torch.cuda.device_count() != 1:
    raise SystemExit("This quantized run must use one visible GPU; set CUDA_VISIBLE_DEVICES=0 before starting Python.")

def normalize(s):
    return " ".join(str(s or "").strip().split())

def script_ok(s):
    return any("\u0600" <= c <= "\u06ff" or "\u0750" <= c <= "\u077f" for c in s)

def is_pair(en, ks):
    en, ks = normalize(en), normalize(ks)
    return (3 <= len(en.split()) <= 100 and 2 <= len(ks.split()) <= 120
            and script_ok(ks) and en.casefold() != ks.casefold())

def is_clean_pair(en, ks):
    """Reject markup and template fragments that caused degenerate generations."""
    en, ks = normalize(en), normalize(ks)
    if not is_pair(en, ks):
        return False
    if "{" in en or "}" in en or "{" in ks or "}" in ks:
        return False
    if re.search(r"</?[A-Za-z][^>]*>", en) or re.search(r"</?[A-Za-z][^>]*>", ks):
        return False
    if "http://" in en.casefold() or "https://" in en.casefold():
        return False
    return True

# Keep only source-attested licensed parallel data. No OCR, auto-translated,
# gated BPCC/Qamar rows, dictionary glosses, or monolingual corpus are included.
silver, gold = [], []
silver_file = DATA / "opus-en-ks/train-silver.jsonl"
if not silver_file.exists():
    raise SystemExit(f"Missing licensed training file: {silver_file}")
for line in silver_file.read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    row = json.loads(line)
    if row.get("license") not in {"CC BY-SA 4.0", "CC BY 3.0", "CC0 1.0", "CC0"}:
        continue
    en, ks = normalize(row.get("english")), normalize(row.get("kashmiri"))
    if is_clean_pair(en, ks):
        silver.append({"english": en, "kashmiri": ks, "tier": "licensed-silver",
                       "source": row.get("source"), "license": row["license"]})

gold_file = DATA / "combined-parallel.jsonl"
if gold_file.exists():
    for line in gold_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        # Explicit human approval is required; pending/source-attested-only rows
        # are not promoted into gold merely because they occur in this file.
        if row.get("humanReview") != "approved-by-project-owner" or row.get("status") != "user-reviewed":
            continue
        en, ks = normalize(row.get("english")), normalize(row.get("kashmiri"))
        if is_clean_pair(en, ks):
            src = row.get("source") or {}
            gold.append({"english": en, "kashmiri": ks, "tier": "owner-approved",
                         "source": src.get("name"), "license": src.get("license")})

# Deduplicate repeated translation strings.
seen = set()
def unique(rows):
    result = []
    for row in rows:
        key = (row["english"].casefold(), row["kashmiri"])
        if key not in seen:
            seen.add(key)
            result.append(row)
    return result
silver, gold = unique(silver), unique(gold)
train_rows = silver + gold
gold_train = [r for r in train_rows if r["tier"] == "owner-approved"]
silver_train = [r for r in train_rows if r["tier"] == "licensed-silver"]
# Repeat human-approved pairs to give them influence without misrepresenting
# them as a large corpus. Keep total human share capped at approximately 20%.
gold_repeat = min(8, max(1, len(silver_train) // max(1, len(gold_train)) // 4))
train_rows = silver_train + gold_train * gold_repeat

# Use the corpus's separately reserved evaluation file, never the training split.
eval_file = DATA / "opus-en-ks/evaluation-silver.jsonl"
if not eval_file.exists():
    raise SystemExit(f"Missing independent evaluation file: {eval_file}")
train_english = {r["english"].casefold() for r in train_rows}
eval_rows = []
for line in eval_file.read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    row = json.loads(line)
    if row.get("license") not in {"CC BY-SA 4.0", "CC BY 3.0", "CC0 1.0", "CC0"}:
        continue
    en, ks = normalize(row.get("english")), normalize(row.get("kashmiri"))
    if is_clean_pair(en, ks) and en.casefold() not in train_english:
        eval_rows.append({"english": en, "kashmiri": ks, "tier": "independent-evaluation",
                          "source": row.get("source"), "license": row["license"]})
eval_rows = unique(eval_rows)
if len(silver_train) < 500 or len(gold_train) < 20 or len(eval_rows) < EVAL_MAX:
    raise SystemExit(f"Insufficient clean data: silver={len(silver_train)}, gold={len(gold_train)}, eval={len(eval_rows)}")

OUT.mkdir(parents=True, exist_ok=True)
tok = AutoTokenizer.from_pretrained(MODEL_ID)
if tok.pad_token is None:
    tok.pad_token = tok.eos_token
# Kaggle's T4 exposes CUDA 13 at runtime but has only FP16 hardware support;
# choose BF16 only for Ampere-class devices and newer.
bf16 = torch.cuda.get_device_capability(0)[0] >= 8 and torch.cuda.is_bf16_supported()
compute_dtype = torch.bfloat16 if bf16 else torch.float16
bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                         bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=compute_dtype)
model = AutoModelForCausalLM.from_pretrained(MODEL_ID, quantization_config=bnb,
                                              torch_dtype=compute_dtype,
                                              device_map={"": torch.cuda.current_device()})
model.config.use_cache = False
model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
peft_config = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, bias="none",
                         target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                                         "gate_proj", "up_proj", "down_proj"],
                         task_type="CAUSAL_LM")
model = get_peft_model(model, peft_config)
model.print_trainable_parameters()

SYSTEM = "Translate the text below to Kashmiri."
def encode(row):
    prompt_messages = [{"role": "system", "content": SYSTEM},
                       {"role": "user", "content": row["english"]}]
    full_messages = prompt_messages + [{"role": "assistant", "content": row["kashmiri"]}]
    prompt = tok.apply_chat_template(prompt_messages, tokenize=False, add_generation_prompt=True)
    full = tok.apply_chat_template(full_messages, tokenize=False, add_generation_prompt=False)
    prompt_ids = tok(prompt, add_special_tokens=False, truncation=True, max_length=384)["input_ids"]
    full_ids = tok(full, add_special_tokens=False, truncation=True, max_length=384)["input_ids"]
    labels = list(full_ids)
    labels[:min(len(prompt_ids), len(labels))] = [-100] * min(len(prompt_ids), len(labels))
    return {"input_ids": full_ids, "attention_mask": [1] * len(full_ids), "labels": labels}

train_ds = Dataset.from_list(train_rows).map(encode, remove_columns=Dataset.from_list(train_rows).column_names)
eval_ds = Dataset.from_list(eval_rows).map(encode, remove_columns=Dataset.from_list(eval_rows).column_names)
collator = DataCollatorForSeq2Seq(tok, model=model, padding=True, label_pad_token_id=-100)
args = TrainingArguments(
    output_dir=str(OUT / "checkpoints"), num_train_epochs=1,
    per_device_train_batch_size=1, per_device_eval_batch_size=1,
    gradient_accumulation_steps=8, learning_rate=1.0e-5,
    warmup_ratio=0.03, lr_scheduler_type="cosine", logging_steps=25,
    eval_strategy="epoch", save_strategy="epoch",
    save_total_limit=2, gradient_checkpointing=True,
    fp16=not bf16, bf16=bf16, optim="paged_adamw_8bit",
    max_grad_norm=0.3, report_to="none", seed=SEED,
    dataloader_num_workers=2, group_by_length=True,
)
trainer = Trainer(model=model, args=args, train_dataset=train_ds,
                  eval_dataset=eval_ds, data_collator=collator)

def generate(text):
    model.eval()
    prompt = tok.apply_chat_template([{"role": "system", "content": SYSTEM},
                                      {"role": "user", "content": text}],
                                     tokenize=False, add_generation_prompt=True)
    inputs = tok(prompt, return_tensors="pt", truncation=True, max_length=256).to(model.device)
    end_of_turn = tok.convert_tokens_to_ids("<end_of_turn>")
    stop_ids = list(dict.fromkeys([int(end_of_turn), int(tok.eos_token_id)]))
    with torch.no_grad():
        output = model.generate(**inputs, max_new_tokens=192, num_beams=1, do_sample=False,
                                repetition_penalty=1.1, no_repeat_ngram_size=3,
                                eos_token_id=stop_ids, pad_token_id=tok.pad_token_id)
    return tok.decode(output[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()

# Measure before/after with the same deterministic held-out examples.
# Deterministic source-stratified subset from the independent evaluation split.
by_source = {}
for row in eval_rows:
    by_source.setdefault(row["source"], []).append(row)
scored_eval = []
for source in sorted(by_source):
    quota = max(1, round(EVAL_MAX * len(by_source[source]) / len(eval_rows)))
    rows = sorted(by_source[source], key=lambda r: hashlib.sha256(r["english"].casefold().encode()).hexdigest())
    scored_eval.extend(rows[:quota])
scored_eval = scored_eval[:EVAL_MAX]
before = [generate(r["english"]) for r in scored_eval]
before_chrf = sacrebleu.corpus_chrf(before, [[r["kashmiri"] for r in scored_eval]]).score
trainer.train()
post = [generate(r["english"]) for r in scored_eval]
after_chrf = sacrebleu.corpus_chrf(post, [[r["kashmiri"] for r in scored_eval]]).score
after_bleu = sacrebleu.corpus_bleu(post, [[r["kashmiri"] for r in scored_eval]]).score
model.save_pretrained(OUT / "adapter")
tok.save_pretrained(OUT / "tokenizer")
base_snapshot = snapshot_download(MODEL_ID, allow_patterns=["LICENSE", "NOTICE", "Gemma_Terms_of_Use.txt", "Gemma_Prohibited_Use_Policy.txt"])
for name in ["LICENSE", "NOTICE", "Gemma_Terms_of_Use.txt", "Gemma_Prohibited_Use_Policy.txt"]:
    source = Path(base_snapshot) / name
    if source.is_file():
        shutil.copy2(source, OUT / name)
shutil.rmtree(OUT / "checkpoints", ignore_errors=True)

report = {
    "candidate": MODEL_ID, "method": "4-bit NF4 QLoRA", "seed": SEED,
    "trainingRowsSilver": len(silver_train), "trainingRowsOwnerApprovedUnique": len(gold_train),
    "ownerApprovedRepeatFactor": gold_repeat, "trainingRowsTotal": len(train_rows),
    "independentHeldOutRows": len(eval_rows), "scoredHeldOutRows": len(scored_eval),
    "silverLicenses": dict(Counter(r["license"] for r in silver_train)),
    "metrics": {"heldoutChrF_before": before_chrf, "heldoutChrF_after": after_chrf,
                "heldoutBLEU_after": after_bleu},
    "samples": [{"english": r["english"], "reference": r["kashmiri"],
                 "before": b, "after": a, "source": r["source"], "license": r["license"]}
                for r, b, a in zip(scored_eval[:64], before[:64], post[:64])],
    "generationControls": {"repetitionPenalty": 1.1, "noRepeatNgramSize": 3,
                           "evaluationSourceCounts": dict(Counter(r["source"] for r in scored_eval))},
    "license": "GPL-3.0 plus Gemma Terms of Use, inherited from the base model",
    "productionDeployed": False,
    "humanReviewRequired": True,
    "trainingExclusions": ["gated BPCC/Qamar", "noncommercial-only data", "YouTube-Commons (no Kashmiri evidence)",
                           "paid LDC-IL", "OCR", "monolingual corpora", "pending review pairs"]
}
(OUT / "training-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: report[k] for k in ["trainingRowsSilver", "trainingRowsOwnerApprovedUnique",
                                           "trainingRowsTotal", "heldOutRows", "metrics", "license"]}, indent=2))
