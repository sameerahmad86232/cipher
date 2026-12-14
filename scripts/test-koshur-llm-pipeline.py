#!/usr/bin/env python3
"""Stdlib-only unit and integration tests for the Koshur Qwen3 LLM pipeline."""

from __future__ import annotations

import ast
import importlib.util
import json
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load_module(name: str, filename: str):
    path = SCRIPTS / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prep_llm = load_module("prepare_koshur_llm_data", "prepare-koshur-llm-data.py")
train_llm = load_module("train_koshur_llm", "train-koshur-llm.py")


class _MockTokenizer:
    eos_token_id = 2
    pad_token_id = 0

    def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=False):
        parts = [f"<{m['role']}>{m['content']}</{m['role']}>" for m in messages]
        if add_generation_prompt:
            parts.append("<assistant>")
        return "".join(parts)

    def __call__(self, text, add_special_tokens=False, truncation=False, max_length=None):
        ids = [ord(ch) % 500 + 10 for ch in text]
        if truncation and max_length:
            ids = ids[:max_length]
        return SimpleNamespace(input_ids=ids)


class KoshurLlmPipelineTests(unittest.TestCase):
    def test_scripts_compile(self) -> None:
        for fname in ("prepare-koshur-llm-data.py", "train-koshur-llm.py", "test-koshur-llm-pipeline.py"):
            path = SCRIPTS / fname
            self.assertTrue(path.is_file(), f"Missing {path}")
            py_compile.compile(str(path), doraise=True)

    def test_notebooks_and_kaggle_metadata(self) -> None:
        colab = json.loads((ROOT / "colab-koshur-llm.ipynb").read_text(encoding="utf-8"))
        self.assertEqual(colab.get("nbformat"), 4)
        code_cells = [c for c in colab["cells"] if c.get("cell_type") == "code"]
        self.assertEqual(len(code_cells), 8)
        for idx, cell in enumerate(code_cells, 1):
            py_lines = [
                (ln[: len(ln) - len(ln.lstrip())] + "pass\n") if ln.lstrip().startswith(("!", "%")) else ln
                for ln in cell["source"]
            ]
            ast.parse("".join(py_lines), filename=f"colab_llm_{idx}.py")

        kdir = ROOT / "kaggle-koshur-llm"
        meta = json.loads((kdir / "kernel-metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["id"], "sameerahmadnajar/koshur-qwen3-llm")
        self.assertTrue(meta["enable_gpu"])
        knb = json.loads((kdir / meta["code_file"]).read_text(encoding="utf-8"))
        for idx, cell in enumerate([c for c in knb["cells"] if c.get("cell_type") == "code"], 1):
            ast.parse("".join(cell["source"]), filename=f"kaggle_llm_{idx}.py")

    def test_local_data_prep_zero_heldout_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "llm-data"
            args = SimpleNamespace(
                data_dir=ROOT / "training-data",
                output=out,
                include_hf=False,
                gold_upsample=2,
                max_cpt_hf_docs=0,
                max_bpcc_pairs=0,
                max_english_replay=0,
                seed=42,
            )
            report = prep_llm.prepare_all(args)
            self.assertGreater(report["cptTrainCount"], 1000)
            self.assertGreater(report["sftTrainCount"], 1000)
            self.assertGreater(report["evalBenchmarkCount"], 500)

            blocked, _ = prep_llm.load_heldout_fingerprints(ROOT / "training-data")
            for split_file in ("cpt_train.jsonl", "cpt_val.jsonl"):
                for line in (out / split_file).read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        fp = prep_llm.dedup_fingerprint(json.loads(line)["text"])
                        self.assertNotIn(fp, blocked)
            for split_file in ("sft_train.jsonl", "sft_val.jsonl"):
                for line in (out / split_file).read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        msgs = json.loads(line)["messages"]
                        self.assertNotIn(prep_llm.dedup_fingerprint(msgs[1]["content"]), blocked)
                        self.assertNotIn(prep_llm.dedup_fingerprint(msgs[2]["content"]), blocked)

    def test_sft_masking_and_cpt_packing(self) -> None:
        tok = _MockTokenizer()
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "salam world"},
        ]
        feat = train_llm.build_masked_sft_features(tok, msgs, max_seq_len=512)
        assert feat is not None
        self.assertEqual(len(feat["input_ids"]), len(feat["labels"]))
        self.assertIn(-100, feat["labels"])
        self.assertTrue(any(x != -100 for x in feat["labels"]))

        docs = [{"text": "کٲشُر زَبان " * 40}, {"text": "اَلسَلامُ عَلَیکُم " * 40}]
        blocks = train_llm.pack_cpt_sequences(tok, docs, block_size=256)
        self.assertGreaterEqual(len(blocks), 2)
        self.assertEqual(len(blocks[0]["input_ids"]), 256)


if __name__ == "__main__":
    unittest.main(verbosity=2)
