#!/usr/bin/env python3
"""Stdlib-only unit and integration test suite for the Bolbosh Pro pipeline."""

from __future__ import annotations

import ast
import importlib.util
import json
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path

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


vowel_restorer = load_module("kashmiri_vowel_restorer", "kashmiri_vowel_restorer.py")
prep_data = load_module("prepare_bolbosh_pro_data", "prepare-bolbosh-pro-data.py")
patch_bolbosh = load_module("patch_bolbosh_pro", "patch-bolbosh-pro.py")
patch_bigvgan = load_module("patch_bigvgan_colab", "patch-bigvgan-colab.py")
infer_mod = load_module("bolbosh_pro_infer", "bolbosh_pro_infer.py")
kaggle_runner = load_module("kaggle_api_runner", "kaggle_api_runner.py")


class SyntaxAndNotebookTests(unittest.TestCase):
    def test_scripts_compile(self) -> None:
        targets = [
            SCRIPTS / "kashmiri_vowel_restorer.py",
            SCRIPTS / "prepare-bolbosh-pro-data.py",
            SCRIPTS / "patch-bolbosh-pro.py",
            SCRIPTS / "extract-bolbosh-gta-mels.py",
            SCRIPTS / "patch-bigvgan-colab.py",
            SCRIPTS / "bolbosh_pro_infer.py",
            SCRIPTS / "kaggle_api_runner.py",
            SCRIPTS / "test-bolbosh-pro-pipeline.py",
        ]
        for path in targets:
            self.assertTrue(path.is_file(), f"Missing script: {path}")
            py_compile.compile(str(path), doraise=True)

    def test_notebook_valid_json_and_python_cells(self) -> None:
        nb_path = ROOT / "colab-bolbosh-pro-tts.ipynb"
        self.assertTrue(nb_path.is_file())
        nb = json.loads(nb_path.read_text(encoding="utf-8"))
        self.assertEqual(nb.get("nbformat"), 4)
        cells = nb.get("cells", [])
        self.assertGreaterEqual(len(cells), 11)

        header_md = "".join(cells[0]["source"])
        self.assertIn(
            "https://colab.research.google.com/github/sameerahmad86232/cipher/blob/main/colab-bolbosh-pro-tts.ipynb",
            header_md,
        )

        code_cells = [c for c in cells if c.get("cell_type") == "code"]
        self.assertEqual(len(code_cells), 11)
        for idx, cell in enumerate(code_cells, 1):
            raw_lines = cell.get("source", [])
            self.assertTrue(raw_lines, f"Code cell {idx} is empty")
            # Strip IPython bang/line-magic lines while preserving indentation before AST parsing
            py_lines = [
                (line[: len(line) - len(line.lstrip())] + "pass\n")
                if line.lstrip().startswith(("!", "%"))
                else line
                for line in raw_lines
            ]
            source = "".join(py_lines)
            ast.parse(source, filename=f"colab_cell_{idx}.py")


class VowelRestorerTests(unittest.TestCase):
    def test_split_into_chunks_respects_boundaries(self) -> None:
        text = "کٲشُر زَبان چھِ واریاہ خوٗبصوٗرَت"
        chunks = vowel_restorer.split_into_chunks(text, 12)
        self.assertTrue(all(len(c) <= 12 for c in chunks))
        self.assertEqual("".join(chunks), text)

    def test_strip_and_preserve_existing_diacritics(self) -> None:
        # "تُہۍ کِتاب" -> authored damma on ت and kasra on ک
        text = "تُہۍ کِتاب"
        base, existing = vowel_restorer.strip_removable_with_map(text)
        self.assertEqual(base, "تہۍ کتاب")
        self.assertEqual(existing[0], "\u064f")  # damma on ت
        self.assertEqual(existing[4], "\u0650")  # kasra on ک

        # Simulate restorer predicting wrong fatha (3) everywhere
        preds = [3 if not ch.isspace() else 0 for ch in base]
        preserved = vowel_restorer.apply_predictions(
            base, preds, existing_marks=existing, preserve_existing=True
        )
        # ت keeps damma, ک keeps kasra; unmarked letters (ہ, ت, ا, ب) receive predicted fatha,
        # while ۍ stays intact
        self.assertTrue(preserved.startswith("تُ"))
        self.assertIn("کِ", preserved)

        overwritten = vowel_restorer.apply_predictions(
            base, preds, existing_marks=existing, preserve_existing=False
        )
        self.assertTrue(overwritten.startswith("تَ"))
        self.assertIn("کَ", overwritten)

    def test_preserve_non_removable_mark(self) -> None:
        # بہٕ has U+0655 (Kashmiri zer) after ہ; restorer must not insert another mark on ہ
        text = "بہٕ"
        base, existing = vowel_restorer.strip_removable_with_map(text)
        preds = [3, 3, 0]
        restored = vowel_restorer.apply_predictions(
            base, preds, existing_marks=existing, preserve_existing=True
        )
        self.assertEqual(restored, "بَہٕ")

    def test_segment_arabic_vs_latin(self) -> None:
        segs = vowel_restorer.split_arabic_segments("سلام Hello دُنیا")
        self.assertEqual(len(segs), 3)
        self.assertTrue(vowel_restorer.has_arabic_script(segs[0]))
        self.assertFalse(vowel_restorer.has_arabic_script(segs[1]))
        self.assertTrue(vowel_restorer.has_arabic_script(segs[2]))


class DataPrepTests(unittest.TestCase):
    def test_normalize_and_validate_text(self) -> None:
        norm = prep_data.normalize_bolbosh_text("كٲشُر\u200c كتاب | يہ\u200f")
        self.assertEqual(norm, "کٲشُر کتاب یہ")
        self.assertTrue(prep_data.is_valid_kashmiri_text(norm))
        self.assertFalse(prep_data.is_valid_kashmiri_text("Hello world only"))
        self.assertFalse(prep_data.is_valid_kashmiri_text(""))

    def test_infer_speaker_id(self) -> None:
        self.assertEqual(prep_data.infer_speaker_id({"speaker_id": 422}, "speaker_id"), 422)
        self.assertEqual(prep_data.infer_speaker_id({"speaker": "423"}, "speaker"), 423)
        self.assertEqual(prep_data.infer_speaker_id({"speaker": "male"}, "speaker"), 422)
        self.assertEqual(prep_data.infer_speaker_id({"speaker": "female"}, "speaker"), 423)
        self.assertEqual(
            prep_data.infer_speaker_id({"audio": {"path": "wavs/KAS_M_WIKI_001.wav"}}, None, "audio"),
            422,
        )
        self.assertEqual(
            prep_data.infer_speaker_id({"audio": {"path": "wavs/KAS_F_CONV_002.wav"}}, None, "audio"),
            423,
        )
        self.assertEqual(prep_data.infer_speaker_id({"speaker_id": 15}, "speaker_id"), 15)

    def test_is_excluded_style(self) -> None:
        excluded = {"ANGER", "DISGUST"}
        self.assertTrue(
            prep_data.is_excluded_style({"audio": {"path": "KAS_M_ANGER_00200.wav"}}, "audio", excluded)
        )
        self.assertFalse(
            prep_data.is_excluded_style({"audio": {"path": "KAS_M_CONV_00200.wav"}}, "audio", excluded)
        )

    def test_hop_alignment_and_stable_split(self) -> None:
        self.assertEqual(prep_data.align_length_to_hop(22050, 256) % 256, 0)
        self.assertEqual(prep_data.align_length_to_hop(100, 256), 256)
        s1 = prep_data.stable_split("کٲشُر", "abc123")
        s2 = prep_data.stable_split("کٲشُر", "abc123")
        self.assertEqual(s1, s2)
        self.assertIn(s1, {"train", "val", "test"})

    def test_classify_by_centroids(self) -> None:
        self.assertEqual(prep_data.classify_by_centroids(0.84, 0.42, 0.70, 0.70, 0.08), 422)
        self.assertEqual(prep_data.classify_by_centroids(0.41, 0.85, 0.70, 0.70, 0.08), 423)
        # Ambiguous margin rejected
        self.assertIsNone(prep_data.classify_by_centroids(0.75, 0.71, 0.70, 0.70, 0.08))
        # Low-cosine IndicVoices speaker rejected
        self.assertIsNone(prep_data.classify_by_centroids(0.55, 0.30, 0.70, 0.70, 0.08))

    def test_compute_centroid_thresholds(self) -> None:
        inter_cos = 0.7761
        male_sims = [0.94 + 0.004 * i for i in range(11)]
        female_sims = [0.89 + 0.007 * i for i in range(11)]
        male_thr, female_thr, stats = prep_data.compute_centroid_thresholds(
            inter_cos, male_sims, female_sims
        )
        self.assertGreater(male_thr, inter_cos)
        self.assertGreater(female_thr, inter_cos)
        self.assertLess(male_thr, stats["maleIntraCos"])
        self.assertLess(female_thr, stats["femaleIntraCos"])
        self.assertGreater(stats["separation"], 0.10)

        self.assertEqual(prep_data.classify_by_centroids(0.96, 0.77, male_thr, female_thr, 0.08), 422)
        self.assertEqual(prep_data.classify_by_centroids(0.76, 0.93, male_thr, female_thr, 0.08), 423)
        # Ambiguous / non-RASA clip below adaptive threshold or margin rejected
        self.assertIsNone(prep_data.classify_by_centroids(0.84, 0.78, male_thr, female_thr, 0.08))
        self.assertIsNone(prep_data.classify_by_centroids(0.78, 0.62, male_thr, female_thr, 0.08))

        with self.assertRaises(ValueError):
            prep_data.compute_centroid_thresholds(0.93, male_sims, female_sims)
        with self.assertRaises(ValueError):
            prep_data.compute_centroid_thresholds(0.86, [0.91, 0.92], [0.90, 0.91])


class UpstreamPatcherTests(unittest.TestCase):
    def test_patch_bolbosh_pro_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "Bolbosh"
            (repo / "matcha" / "data").mkdir(parents=True)
            (repo / "matcha" / "utils").mkdir(parents=True)
            (repo / "matcha" / "models").mkdir(parents=True)

            (repo / "matcha" / "data" / "text_mel_datamodule.py").write_text(
                "class TextMelDataset:\n"
                "    def get_mel(self, filepath):\n"
                "        audio, sr = ta.load(filepath)\n"
                "        assert sr == self.sample_rate\n"
                "        return audio\n\n"
                "    def __getitem__(self, index):\n"
                "        while True:\n"
                "            info = ta.info(self.filepaths_and_text[index][0])\n"
                "            return self.get_datapoint(self.filepaths_and_text[index])\n\n"
                "    def __len__(self):\n"
                "        return len(self.filepaths_and_text)\n",
                encoding="utf-8",
            )
            (repo / "matcha" / "utils" / "utils.py").write_text(
                "import numpy as np\n\n"
                "def save_figure_to_numpy(fig):\n"
                '    data = np.fromstring(fig.canvas.tostring_rgb(), dtype=np.uint8, sep="")\n'
                "    data = data.reshape(fig.canvas.get_width_height()[::-1] + (3,))\n"
                "    return data\n",
                encoding="utf-8",
            )
            (repo / "matcha" / "models" / "matcha_tts.py").write_text(
                "class MatchaTTS:\n"
                "    def __init__(self, data_statistics):\n"
                "        self.update_data_statistics(data_statistics)\n",
                encoding="utf-8",
            )
            (repo / "matcha" / "models" / "baselightningmodule.py").write_text(
                "class BaseLightningClass:\n"
                "    def configure_optimizers(self):\n"
                "        optimizer = self.hparams.optimizer(params=self.parameters())\n"
                "        return {'optimizer': optimizer}\n",
                encoding="utf-8",
            )
            (repo / "matcha" / "cli.py").write_text(
                "def load_hifigan(checkpoint_path, device):\n"
                '    hifigan.load_state_dict(torch.load(checkpoint_path, map_location=device)["generator"])\n'
                "def load_matcha(model_name, checkpoint_path, device):\n"
                "    model = MatchaTTS.load_from_checkpoint(checkpoint_path, map_location=device)\n"
                "    return model\n",
                encoding="utf-8",
            )

            patch_bolbosh.apply_all(repo)
            first_pass = {
                p.relative_to(repo): p.read_text(encoding="utf-8")
                for p in repo.rglob("*.py")
            }
            for rel, code in first_pass.items():
                ast.parse(code, filename=str(rel))

            self.assertIn("BOLBOSH_PRO_DATALOADER_PATCH", first_pass[Path("matcha/data/text_mel_datamodule.py")])
            self.assertIn("BOLBOSH_PRO_SOUNDFILE_FALLBACK", first_pass[Path("matcha/data/text_mel_datamodule.py")])
            self.assertIn("buffer_rgba", first_pass[Path("matcha/utils/utils.py")])
            self.assertIn("BOLBOSH_TRAIN_STAGE", first_pass[Path("matcha/models/matcha_tts.py")])
            self.assertIn("requires_grad", first_pass[Path("matcha/models/baselightningmodule.py")])
            self.assertIn("weights_only=False", first_pass[Path("matcha/cli.py")])

            # Second run must be strictly idempotent
            patch_bolbosh.apply_all(repo)
            for rel, prev in first_pass.items():
                self.assertEqual((repo / rel).read_text(encoding="utf-8"), prev)

    def test_patch_bigvgan_colab_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "BigVGAN"
            repo.mkdir(parents=True)

            (repo / "utils.py").write_text(
                "def load_checkpoint(filepath, device):\n"
                "    checkpoint_dict = torch.load(filepath, map_location=device)\n"
                "    return checkpoint_dict\n",
                encoding="utf-8",
            )
            (repo / "meldataset.py").write_text(
                "def get_dataset_filelist(a):\n"
                "    for i in range(len(a.list_input_unseen_validation_file)):\n"
                '        with open(a.list_input_unseen_validation_file[i], "r", encoding="utf-8") as fi:\n'
                "            pass\n\n"
                "class MelDataset:\n"
                "    def __getitem__(self, index):\n"
                "        if True:\n"
                "            if True:\n"
                "                if True:\n"
                "                    if audio.size(1) >= self.segment_size:\n"
                "                        mel_start = random.randint(0, mel.size(2) - frames_per_seg - 1)\n",
                encoding="utf-8",
            )
            (repo / "train.py").write_text(
                "def train(rank, a, h):\n"
                "    # Load the latest checkpoint if exists\n"
                "    steps = 0\n"
                "    if cp_g is None or cp_do is None:\n"
                "        state_dict_do = None\n"
                "        last_epoch = -1\n"
                "    else:\n"
                "        state_dict_g = load_checkpoint(cp_g, device)\n"
                "        state_dict_do = load_checkpoint(cp_do, device)\n"
                '        generator.load_state_dict(state_dict_g["generator"])\n'
                '        mpd.load_state_dict(state_dict_do["mpd"])\n'
                '        mrd.load_state_dict(state_dict_do["mrd"])\n'
                '        steps = state_dict_do["steps"] + 1\n'
                '        last_epoch = state_dict_do["epoch"]\n'
                "    def validate():\n"
                "        if True:\n"
                "            if True:\n"
                "                if True:\n"
                '                    val_pesq_tot += pesq(16000, y_int_16k, y_g_hat_int_16k, "wb")\n'
                "    for epoch in range(1):\n"
                "        for batch in [1]:\n"
                "            # BigVGAN-v2 learning rate scheduler is changed from epoch-level to step-level\n"
                "            scheduler_g.step()\n"
                "            scheduler_d.step()\n"
                "\n"
                "        if rank == 0:\n"
                "            print(\n"
                '                f"Time taken for epoch {epoch + 1} is {int(time.time() - start)} sec\\n"\n'
                "            )\n",
                encoding="utf-8",
            )

            patch_bigvgan.apply_all(repo)
            first_pass = {
                p.name: p.read_text(encoding="utf-8") for p in repo.glob("*.py")
            }
            for fname, code in first_pass.items():
                ast.parse(code, filename=fname)

            self.assertIn("weights_only=False", first_pass["utils.py"])
            self.assertIn("BOLBOSH_PRO_MEL_START_PATCH", first_pass["meldataset.py"])
            self.assertIn("BOLBOSH_PRO_UNSEEN_SKIP_PATCH", first_pass["meldataset.py"])
            self.assertIn("BIGVGAN_RESET_OPTIM", first_pass["train.py"])
            self.assertIn("BIGVGAN_MAX_STEPS", first_pass["train.py"])
            self.assertIn("BOLBOSH_PRO_PESQ_GUARD_PATCH", first_pass["train.py"])

            patch_bigvgan.apply_all(repo)
            for fname, prev in first_pass.items():
                self.assertEqual((repo / fname).read_text(encoding="utf-8"), prev)


class InferAndReportTests(unittest.TestCase):
    def test_benchmark_and_gallery_html(self) -> None:
        self.assertEqual(len(infer_mod.BENCHMARK_SENTENCES), 6)
        speakers = {s["spk"] for s in infer_mod.BENCHMARK_SENTENCES}
        self.assertEqual(speakers, {422, 423})
        samples = [
            {
                "arm": "01_stock_hifigan",
                "sentenceId": "plain_01_greeting",
                "spk": 422,
                "diacritized": False,
                "relativePath": "01_stock_hifigan/plain_01_greeting.wav",
                "seconds": 2.4,
                "rtf": 0.12,
                "rms": 0.09,
                "clippedSamples": 0,
                "utmos": 3.4,
                "modelInputText": "السلام علیکم",
            }
        ]
        summary = infer_mod.summarize_ab_report(samples)
        self.assertEqual(summary["01_stock_hifigan"]["meanUtmos"], 3.4)
        html_doc = infer_mod.build_listening_gallery_html(
            {"summary": summary, "samples": samples}, infer_mod.BENCHMARK_SENTENCES
        )
        self.assertIn("<audio controls", html_doc)
        self.assertIn("01_stock_hifigan", html_doc)


class KaggleKernelAndRunnerTests(unittest.TestCase):
    def test_kaggle_kernels_metadata_and_notebooks(self) -> None:
        expected_kernels = [
            ("kaggle-bolbosh-pro-quickwin-eval", "sameerahmadnajar/bolbosh-pro-quickwin-eval", "Bolbosh Pro QuickWin Eval"),
            ("kaggle-bolbosh-pro-acoustic-train", "sameerahmadnajar/bolbosh-pro-acoustic-train", "Bolbosh Pro Acoustic Train"),
            ("kaggle-bolbosh-pro-bigvgan-gta", "sameerahmadnajar/bolbosh-pro-bigvgan-gta", "Bolbosh Pro BigVGAN GTA"),
        ]
        for folder_name, expected_id, expected_title in expected_kernels:
            kdir = ROOT / folder_name
            meta = json.loads((kdir / "kernel-metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["id"], expected_id)
            self.assertEqual(meta["title"], expected_title)
            self.assertEqual(expected_title.lower().replace(" ", "-"), expected_id.split("/", 1)[1])
            self.assertTrue(meta["enable_gpu"])
            self.assertTrue(meta["enable_internet"])
            self.assertEqual(meta["kernel_type"], "notebook")

            nb = json.loads((kdir / meta["code_file"]).read_text(encoding="utf-8"))
            self.assertEqual(nb.get("nbformat"), 4)
            code_cells = [c for c in nb.get("cells", []) if c.get("cell_type") == "code"]
            self.assertGreaterEqual(len(code_cells), 4)
            for idx, cell in enumerate(code_cells, 1):
                src = "".join(cell["source"])
                self.assertTrue(src.strip())
                ast.parse(src, filename=f"{folder_name}_cell_{idx}.py")

            payload = kaggle_runner.build_push_payload(kdir)
            self.assertEqual(payload["slug"], expected_id)
            self.assertEqual(payload["newTitle"], expected_title)
            self.assertTrue(payload["enableGpu"])
            self.assertTrue(payload["enableInternet"])
            pushed_nb = json.loads(payload["text"])
            for cell in pushed_nb["cells"]:
                self.assertIsInstance(cell["source"], str)

    def test_kaggle_log_parser_and_ref_parser(self) -> None:
        self.assertEqual(
            kaggle_runner.parse_user_slug("sameerahmadnajar/bolbosh-pro-quickwin-eval"),
            ("sameerahmadnajar", "bolbosh-pro-quickwin-eval"),
        )
        raw_log = json.dumps({"stream_name": "stdout", "time": 1.2, "data": "hello\nworld\n"})
        parsed = kaggle_runner.parse_kaggle_log(raw_log)
        self.assertEqual(parsed, ["[stdout] hello", "[stdout] world"])

    def test_prepare_excludes_hf_test_split(self) -> None:
        src = (SCRIPTS / "prepare-bolbosh-pro-data.py").read_text(encoding="utf-8")
        self.assertIn('for split_name in ("train", "validation", "val"):', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
