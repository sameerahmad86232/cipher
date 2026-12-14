#!/usr/bin/env python3
"""Apply idempotent Bolbosh Pro training & inference patches to gaash-lab/Bolbosh.

Patches:
  1. matcha/data/text_mel_datamodule.py: replace legacy torchaudio.info retry loop
     and add a soundfile fallback in get_mel for newer PyTorch/torchaudio Colab images.
  2. matcha/utils/utils.py: update save_figure_to_numpy for Matplotlib >= 3.10.
  3. matcha/models/matcha_tts.py: add BOLBOSH_TRAIN_STAGE ('stage1', 'stage2', 'full')
     layer freezing logic.
  4. matcha/models/baselightningmodule.py: pass only trainable parameters to optimizer.
  5. matcha/cli.py: pass weights_only=False to torch.load / load_from_checkpoint.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def patch_datamodule(path: Path) -> None:
    source = path.read_text(encoding="utf-8")

    # 1a. Replace infinite __getitem__ retry loop using removed torchaudio.info
    if "BOLBOSH_PRO_DATALOADER_PATCH" not in source:
        start_anchor = "    def __getitem__(self, index):"
        end_anchor = "    def __len__(self):"
        if start_anchor not in source:
            raise SystemExit(f"Expected __getitem__ anchor not found in {path}")
        start = source.index(start_anchor)
        if end_anchor not in source[start:]:
            raise SystemExit(f"Expected __len__ anchor not found in {path}")
        end = source.index(end_anchor, start)
        replacement = (
            "    def __getitem__(self, index):\n"
            "        # BOLBOSH_PRO_DATALOADER_PATCH\n"
            "        # Clips are pre-validated by prepare-bolbosh-pro-data.py; fail loudly on bad rows.\n"
            "        return self.get_datapoint(self.filepaths_and_text[index])\n\n"
        )
        source = source[:start] + replacement + source[end:]

    # 1b. Add soundfile fallback in get_mel
    if "BOLBOSH_PRO_SOUNDFILE_FALLBACK" not in source:
        mel_anchor = "    def get_mel(self, filepath):\n        audio, sr = ta.load(filepath)\n"
        if mel_anchor not in source:
            raise SystemExit(f"Expected get_mel anchor not found in {path}")
        mel_replacement = (
            "    def get_mel(self, filepath):\n"
            "        # BOLBOSH_PRO_SOUNDFILE_FALLBACK\n"
            "        try:\n"
            "            audio, sr = ta.load(filepath)\n"
            "        except Exception:\n"
            "            import soundfile as sf\n"
            '            wav, sr = sf.read(filepath, dtype="float32", always_2d=False)\n'
            "            if wav.ndim == 2:\n"
            "                wav = wav.mean(axis=1)\n"
            "            audio = torch.from_numpy(wav).unsqueeze(0)\n"
        )
        source = source.replace(mel_anchor, mel_replacement, 1)

    path.write_text(source, encoding="utf-8")
    print(f"[ok] Patched {path}")


def patch_utils(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    if "BOLBOSH_PRO_MATPLOTLIB_PATCH" in source:
        print(f"[skip] Already patched {path}")
        return
    old_helper = (
        "def save_figure_to_numpy(fig):\n"
        '    data = np.fromstring(fig.canvas.tostring_rgb(), dtype=np.uint8, sep="")\n'
        "    data = data.reshape(fig.canvas.get_width_height()[::-1] + (3,))\n"
        "    return data\n"
    )
    new_helper = (
        "def save_figure_to_numpy(fig):\n"
        "    # BOLBOSH_PRO_MATPLOTLIB_PATCH\n"
        "    return np.asarray(fig.canvas.buffer_rgba(), dtype=np.uint8)[:, :, :3].copy()\n"
    )
    if old_helper not in source:
        raise SystemExit(f"Expected save_figure_to_numpy anchor not found in {path}")
    path.write_text(source.replace(old_helper, new_helper, 1), encoding="utf-8")
    print(f"[ok] Patched {path}")


def patch_matcha_tts(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    if "BOLBOSH_PRO_STAGE_FREEZE_PATCH" in source:
        print(f"[skip] Already patched {path}")
        return
    anchor = "        self.update_data_statistics(data_statistics)\n"
    if source.count(anchor) != 1:
        raise SystemExit(f"Expected MatchaTTS anchor not found cleanly in {path}")
    replacement = anchor + """
        # BOLBOSH_PRO_STAGE_FREEZE_PATCH
        import os

        train_stage = os.environ.get("BOLBOSH_TRAIN_STAGE", "full").strip().lower()
        if train_stage == "stage1":
            for param in self.encoder.parameters():
                param.requires_grad = False
        elif train_stage == "stage2":
            for param in self.encoder.parameters():
                param.requires_grad = False
            for module in (getattr(self.encoder, "proj_m", None), getattr(self.encoder, "proj_w", None)):
                if module is not None:
                    for param in module.parameters():
                        param.requires_grad = True
            enc = getattr(self.encoder, "encoder", None)
            if enc is not None:
                for attr in ("attn_layers", "norm_layers_1", "ffn_layers", "norm_layers_2"):
                    layers = getattr(enc, attr, None)
                    if layers is not None:
                        for layer in list(layers)[-2:]:
                            for param in layer.parameters():
                                param.requires_grad = True
        elif train_stage not in ("full", ""):
            raise ValueError(f"Unsupported BOLBOSH_TRAIN_STAGE: {train_stage!r}")
"""
    path.write_text(source.replace(anchor, replacement, 1), encoding="utf-8")
    print(f"[ok] Patched {path}")


def patch_base_lightning(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    if "BOLBOSH_PRO_TRAINABLE_PARAMS_PATCH" in source:
        print(f"[skip] Already patched {path}")
        return
    anchor = "        optimizer = self.hparams.optimizer(params=self.parameters())\n"
    if source.count(anchor) != 1:
        raise SystemExit(f"Expected optimizer anchor not found cleanly in {path}")
    replacement = (
        "        # BOLBOSH_PRO_TRAINABLE_PARAMS_PATCH\n"
        "        trainable_params = [p for p in self.parameters() if p.requires_grad]\n"
        "        optimizer = self.hparams.optimizer(params=trainable_params)\n"
    )
    path.write_text(source.replace(anchor, replacement, 1), encoding="utf-8")
    print(f"[ok] Patched {path}")


def patch_cli(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    if "BOLBOSH_PRO_CLI_WEIGHTS_ONLY_PATCH" in source:
        print(f"[skip] Already patched {path}")
        return
    old_hifigan = 'torch.load(checkpoint_path, map_location=device)["generator"]'
    new_hifigan = 'torch.load(checkpoint_path, map_location=device, weights_only=False)["generator"]'
    old_matcha = "MatchaTTS.load_from_checkpoint(checkpoint_path, map_location=device)"
    new_matcha = "MatchaTTS.load_from_checkpoint(checkpoint_path, map_location=device, weights_only=False)"
    if old_hifigan not in source or old_matcha not in source:
        raise SystemExit(f"Expected torch.load/load_from_checkpoint anchors not found in {path}")
    source = "# BOLBOSH_PRO_CLI_WEIGHTS_ONLY_PATCH\n" + source
    source = source.replace(old_hifigan, new_hifigan, 1).replace(old_matcha, new_matcha, 1)
    path.write_text(source, encoding="utf-8")
    print(f"[ok] Patched {path}")


def apply_all(repo_dir: Path) -> None:
    repo = repo_dir.resolve()
    patch_datamodule(repo / "matcha" / "data" / "text_mel_datamodule.py")
    patch_utils(repo / "matcha" / "utils" / "utils.py")
    patch_matcha_tts(repo / "matcha" / "models" / "matcha_tts.py")
    patch_base_lightning(repo / "matcha" / "models" / "baselightningmodule.py")
    patch_cli(repo / "matcha" / "cli.py")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", type=Path, default=Path("/content/Bolbosh"))
    args = parser.parse_args()
    apply_all(args.repo_dir)


if __name__ == "__main__":
    main()
