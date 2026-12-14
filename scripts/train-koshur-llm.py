#!/usr/bin/env python3
"""Train, evaluate, and merge Koshur Qwen3 (4B / 1.7B) via 4-bit QLoRA.

Stages:
  cpt   - Continued Pretraining on Kashmiri monolingual + English replay docs
  sft   - Conversational & Translation ChatML SFT with assistant-only loss masking
  eval  - Compare Base vs Fine-Tuned on FLORES+/OPUS/UD Zaan (chrF++, BLEU) + Chat
  merge - Merge LoRA adapter into standalone FP16/BF16 Hugging Face directory
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
from pathlib import Path
from typing import Any

DEFAULT_MODEL_ID = "Qwen/Qwen3-4B-Instruct-2507"
DEFAULT_SYSTEM_PROMPT = (
    "تُہۍ چھِو اَکھ مٲہِر کٲشُر مَدَتگار (Koshur AI Assistant)۔ "
    "صرف صاف، قُدرَتی تہٕ صٔحیٖح کٲشُر (یا یَتھ زَبانہِ منٛز صٲرِف پُژھِ) منٛز جَواب دیِو۔"
)

CHAT_SHOWCASE_PROMPTS = [
    ("ks_greeting", "اَلسَلامُ عَلَیکُم! تُہۍ کِتھ پٲٹھۍ چھِو؟ مےٚ ہٮ۪کِو کٲشُر زَبانہِ مُتعلِق مَدَتھ کٔرِتھ؟"),
    ("ks_essay", "کٔشیٖرِ ہٕنٛدِس قُدرَتی حُسنَس پؠٹھ ژور پانٛژھ جُملہٕ کٲشُر منٛز لیکھِو۔"),
    ("roman_ks", "Asalamualikum, toh kyazi chiv kashur zabaan parnaawan?"),
    ("en_to_ks", "Translate this English sentence into natural Perso-Arabic Kashmiri:\nKnowledge is the greatest wealth and guides a person to the right path."),
    ("ks_to_en", "یَتھ کٲشِرِس جُملَس کَرِو اَنٛگریٖزی منٛز تَرجَمہٕ:\nاَسہِ گَژھِ پَنٕنۍ مٲج زَبان صاف لِکھُن تہٕ پَرُن۔"),
]


def load_jsonl(path: Path, limit: int = 0) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            rows.append(json.loads(line))
            if limit and len(rows) >= limit:
                break
    return rows


def build_masked_sft_features(
    tokenizer: Any,
    messages: list[dict[str, str]],
    max_seq_len: int = 1024,
) -> dict[str, list[int]] | None:
    """Tokenize a ChatML conversation and mask non-assistant tokens with -100."""
    if len(messages) < 2 or messages[-1].get("role") != "assistant":
        return None

    prompt_text = tokenizer.apply_chat_template(
        messages[:-1],
        tokenize=False,
        add_generation_prompt=True,
    )
    full_text = tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=False,
    )
    prompt_ids = tokenizer(prompt_text, add_special_tokens=False).input_ids
    full_ids = tokenizer(full_text, add_special_tokens=False, truncation=True, max_length=max_seq_len).input_ids

    if len(full_ids) <= len(prompt_ids) + 2:
        return None

    prompt_len = min(len(prompt_ids), len(full_ids))
    labels = ([-100] * prompt_len) + list(full_ids[prompt_len:])
    return {
        "input_ids": list(full_ids),
        "attention_mask": [1] * len(full_ids),
        "labels": labels,
    }


def pack_cpt_sequences(
    tokenizer: Any,
    docs: list[dict[str, Any]],
    block_size: int = 1024,
) -> list[dict[str, list[int]]]:
    """Concatenate and chunk documents into fixed-length causal LM blocks."""
    eos_id = tokenizer.eos_token_id or tokenizer.pad_token_id
    buffer: list[int] = []
    blocks: list[dict[str, list[int]]] = []
    for doc in docs:
        text = str(doc.get("text") or "").strip()
        if not text:
            continue
        ids = tokenizer(text, add_special_tokens=False).input_ids
        if not ids:
            continue
        buffer.extend(ids)
        if eos_id is not None:
            buffer.append(int(eos_id))
        while len(buffer) >= block_size:
            chunk = buffer[:block_size]
            buffer = buffer[block_size:]
            blocks.append(
                {
                    "input_ids": chunk,
                    "attention_mask": [1] * block_size,
                    "labels": list(chunk),
                }
            )
    if len(buffer) >= max(128, block_size // 4):
        blocks.append(
            {
                "input_ids": buffer,
                "attention_mask": [1] * len(buffer),
                "labels": list(buffer),
            }
        )
    return blocks


def _load_bnb_model_and_tokenizer(model_id: str, adapter_path: Path | None = None, trainable: bool = True):
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    tok_source = str(adapter_path) if (adapter_path and (adapter_path / "tokenizer_config.json").is_file()) else model_id
    tokenizer = AutoTokenizer.from_pretrained(tok_source, use_fast=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16
    bnb_cfg = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=compute_dtype,
    )
    model = AutoModelForCausalLM.from_pretrained(
        model_id,
        quantization_config=bnb_cfg,
        device_map="auto",
        torch_dtype=compute_dtype,
    )
    model.config.use_cache = not trainable

    if adapter_path is not None:
        if trainable:
            model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
        model = PeftModel.from_pretrained(model, str(adapter_path), is_trainable=trainable)
    elif trainable:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
        lora_cfg = LoraConfig(
            r=32,
            lora_alpha=64,
            lora_dropout=0.05,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        )
        model = get_peft_model(model, lora_cfg)
    if trainable:
        model.print_trainable_parameters()
    return model, tokenizer, use_bf16


def run_cpt(args: argparse.Namespace) -> None:
    from datasets import Dataset
    from transformers import DataCollatorForSeq2Seq, Trainer, TrainingArguments

    data_dir = args.data_dir.resolve()
    out_dir = args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    model, tokenizer, use_bf16 = _load_bnb_model_and_tokenizer(args.model_id, trainable=True)
    train_docs = load_jsonl(data_dir / "cpt_train.jsonl", limit=args.max_samples)
    val_docs = load_jsonl(data_dir / "cpt_val.jsonl", limit=min(500, args.max_samples) if args.max_samples else 0)

    train_blocks = pack_cpt_sequences(tokenizer, train_docs, block_size=args.max_seq_len)
    val_blocks = pack_cpt_sequences(tokenizer, val_docs, block_size=args.max_seq_len)
    if not train_blocks:
        raise SystemExit("No CPT training blocks produced")

    train_ds = Dataset.from_list(train_blocks)
    val_ds = Dataset.from_list(val_blocks) if val_blocks else None

    train_args = TrainingArguments(
        output_dir=str(out_dir),
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        warmup_ratio=0.05,
        lr_scheduler_type="cosine",
        logging_steps=20,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=2,
        eval_strategy="steps" if val_ds is not None else "no",
        eval_steps=args.save_steps,
        bf16=use_bf16,
        fp16=not use_bf16,
        gradient_checkpointing=True,
        optim="paged_adamw_8bit",
        report_to="tensorboard",
        logging_dir=str(out_dir / "tb"),
        seed=args.seed,
    )
    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=DataCollatorForSeq2Seq(tokenizer=tokenizer, pad_to_multiple_of=8, label_pad_token_id=-100),
    )
    resume = any(out_dir.glob("checkpoint-*")) and args.resume
    trainer.train(resume_from_checkpoint=resume)
    final_dir = out_dir / "final_adapter"
    model.save_pretrained(str(final_dir))
    tokenizer.save_pretrained(str(final_dir))
    print(f"[cpt] Saved adapter to {final_dir}")


def run_sft(args: argparse.Namespace) -> None:
    from datasets import Dataset
    from transformers import DataCollatorForSeq2Seq, Trainer, TrainingArguments

    data_dir = args.data_dir.resolve()
    out_dir = args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    adapter_in = args.adapter_path.resolve() if args.adapter_path else None
    model, tokenizer, use_bf16 = _load_bnb_model_and_tokenizer(args.model_id, adapter_path=adapter_in, trainable=True)

    raw_train = load_jsonl(data_dir / "sft_train.jsonl", limit=args.max_samples)
    raw_val = load_jsonl(data_dir / "sft_val.jsonl", limit=min(500, args.max_samples) if args.max_samples else 0)

    train_feats = [f for r in raw_train if (f := build_masked_sft_features(tokenizer, r["messages"], args.max_seq_len))]
    val_feats = [f for r in raw_val if (f := build_masked_sft_features(tokenizer, r["messages"], args.max_seq_len))]
    if not train_feats:
        raise SystemExit("No valid SFT training features produced")

    train_ds = Dataset.from_list(train_feats)
    val_ds = Dataset.from_list(val_feats) if val_feats else None

    train_args = TrainingArguments(
        output_dir=str(out_dir),
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        warmup_ratio=0.05,
        lr_scheduler_type="cosine",
        logging_steps=20,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=2,
        eval_strategy="steps" if val_ds is not None else "no",
        eval_steps=args.save_steps,
        load_best_model_at_end=val_ds is not None and args.max_steps <= 0,
        metric_for_best_model="eval_loss",
        bf16=use_bf16,
        fp16=not use_bf16,
        gradient_checkpointing=True,
        optim="paged_adamw_8bit",
        report_to="tensorboard",
        logging_dir=str(out_dir / "tb"),
        seed=args.seed,
    )
    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=DataCollatorForSeq2Seq(tokenizer=tokenizer, pad_to_multiple_of=8, label_pad_token_id=-100),
    )
    resume = any(out_dir.glob("checkpoint-*")) and args.resume
    trainer.train(resume_from_checkpoint=resume)
    final_dir = out_dir / "final_adapter"
    model.save_pretrained(str(final_dir))
    tokenizer.save_pretrained(str(final_dir))
    print(f"[sft] Saved adapter to {final_dir}")


def _generate_reply(model: Any, tokenizer: Any, user_prompt: str, max_new_tokens: int = 192) -> str:
    import torch

    messages = [
        {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    prompt_text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(prompt_text, return_tensors="pt").to(model.device)
    with torch.inference_mode():
        out = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=False,
            pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
        )
    gen_ids = out[0][inputs["input_ids"].shape[1]:]
    return tokenizer.decode(gen_ids, skip_special_tokens=True).strip()


def run_eval(args: argparse.Namespace) -> None:
    import sacrebleu
    import torch

    out_dir = args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bench = load_jsonl(args.data_dir.resolve() / "eval_benchmark.jsonl", limit=args.eval_max)

    results: dict[str, Any] = {"evalCount": len(bench), "arms": {}, "chatShowcase": []}

    arms = [("base", None)]
    if args.adapter_path is not None:
        arms.append(("koshur_finetuned", args.adapter_path.resolve()))

    for arm_name, adapter_p in arms:
        model, tokenizer, _ = _load_bnb_model_and_tokenizer(args.model_id, adapter_path=adapter_p, trainable=False)
        model.eval()
        hyps: list[str] = []
        refs: list[str] = []
        for row in bench:
            prompt = f"Translate this English sentence into natural Perso-Arabic Kashmiri:\n{row['english']}"
            hyps.append(_generate_reply(model, tokenizer, prompt, max_new_tokens=160))
            refs.append(row["kashmiri"])
        chrf = sacrebleu.corpus_chrf(hyps, [refs], word_order=2).score if hyps else 0.0
        bleu = sacrebleu.corpus_bleu(hyps, [refs]).score if hyps else 0.0
        results["arms"][arm_name] = {
            "chrfPlusPlus": round(float(chrf), 3),
            "bleu": round(float(bleu), 3),
            "samples": [{"en": b["english"], "ref": b["kashmiri"], "hyp": h} for b, h in zip(bench[:10], hyps[:10])],
        }
        for key, prompt in CHAT_SHOWCASE_PROMPTS:
            reply = _generate_reply(model, tokenizer, prompt, max_new_tokens=220)
            results["chatShowcase"].append({"arm": arm_name, "key": key, "prompt": prompt, "reply": reply})
        del model
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    report_path = out_dir / "eval-report.json"
    report_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"evalCount": results["evalCount"], "arms": {k: {m: v[m] for m in ("chrfPlusPlus", "bleu")} for k, v in results["arms"].items()}}, indent=2))


def run_merge(args: argparse.Namespace) -> None:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if args.adapter_path is None:
        raise SystemExit("--adapter-path is required for --stage merge")
    merged_dir = args.output_dir.resolve()
    if merged_dir.exists():
        shutil.rmtree(merged_dir)
    merged_dir.mkdir(parents=True, exist_ok=True)

    dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else torch.float16
    base = AutoModelForCausalLM.from_pretrained(args.model_id, torch_dtype=dtype, device_map="cpu")
    model = PeftModel.from_pretrained(base, str(args.adapter_path.resolve()))
    merged = model.merge_and_unload()
    merged.save_pretrained(str(merged_dir), safe_serialization=True)

    tok = AutoTokenizer.from_pretrained(str(args.adapter_path.resolve()), use_fast=True)
    tok.save_pretrained(str(merged_dir))
    print(f"[merge] Saved merged FP16/BF16 model to {merged_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("cpt", "sft", "eval", "merge"), required=True)
    parser.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    parser.add_argument("--data-dir", type=Path, default=Path("/content/koshur-llm-data"))
    parser.add_argument("--output-dir", type=Path, default=Path("/content/koshur-llm-out"))
    parser.add_argument("--adapter-path", type=Path, default=None)
    parser.add_argument("--max-seq-len", type=int, default=1024)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--max-steps", type=int, default=-1)
    parser.add_argument("--save-steps", type=int, default=250)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--max-samples", type=int, default=0)
    parser.add_argument("--eval-max", type=int, default=120)
    parser.add_argument("--seed", type=int, default=2603)
    parser.add_argument("--no-resume", dest="resume", action="store_false")
    parser.set_defaults(resume=True)
    args = parser.parse_args()

    if args.stage == "cpt":
        run_cpt(args)
    elif args.stage == "sft":
        run_sft(args)
    elif args.stage == "eval":
        run_eval(args)
    elif args.stage == "merge":
        run_merge(args)


if __name__ == "__main__":
    main()
