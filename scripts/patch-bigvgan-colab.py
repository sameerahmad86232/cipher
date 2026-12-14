#!/usr/bin/env python3
"""Apply idempotent Colab fine-tuning & PyTorch >= 2.6 patches to NVIDIA/BigVGAN.

Patches:
  1. utils.py: pass weights_only=False to torch.load inside load_checkpoint.
  2. meldataset.py: clamp mel_start when audio == segment_size and allow skipping
     'none' entries in list_input_unseen_validation_file.
  3. train.py:
     - Support BIGVGAN_RESET_OPTIM=1 (load pretrained generator + mpd + mrd weights
       while resetting steps/epoch/optimizers so fine-tuning runs cleanly from step 0).
     - Guard pesq(...) in validate() against occasional short-clip exceptions.
     - Support BIGVGAN_MAX_STEPS to stop cleanly and emit g_final.pt.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def patch_utils(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    if "BOLBOSH_PRO_WEIGHTS_ONLY_PATCH" in source:
        print(f"[skip] Already patched {path}")
        return
    old = "    checkpoint_dict = torch.load(filepath, map_location=device)\n"
    new = "    checkpoint_dict = torch.load(filepath, map_location=device, weights_only=False)  # BOLBOSH_PRO_WEIGHTS_ONLY_PATCH\n"
    if old not in source:
        raise SystemExit(f"Expected load_checkpoint anchor not found in {path}")
    path.write_text(source.replace(old, new, 1), encoding="utf-8")
    print(f"[ok] Patched {path}")


def patch_meldataset(path: Path) -> None:
    source = path.read_text(encoding="utf-8")

    if "BOLBOSH_PRO_UNSEEN_SKIP_PATCH" not in source:
        old_unseen = (
            "    for i in range(len(a.list_input_unseen_validation_file)):\n"
            '        with open(a.list_input_unseen_validation_file[i], "r", encoding="utf-8") as fi:\n'
        )
        new_unseen = (
            "    # BOLBOSH_PRO_UNSEEN_SKIP_PATCH\n"
            "    for i in range(len(a.list_input_unseen_validation_file)):\n"
            "        unseen_file = a.list_input_unseen_validation_file[i]\n"
            '        if not unseen_file or str(unseen_file).strip().lower() == "none":\n'
            "            continue\n"
            '        with open(unseen_file, "r", encoding="utf-8") as fi:\n'
        )
        if old_unseen not in source:
            raise SystemExit(f"Expected unseen validation anchor not found in {path}")
        source = source.replace(old_unseen, new_unseen, 1)

    if "BOLBOSH_PRO_MEL_START_PATCH" not in source:
        old_mel_start = (
            "                    if audio.size(1) >= self.segment_size:\n"
            "                        mel_start = random.randint(0, mel.size(2) - frames_per_seg - 1)\n"
        )
        new_mel_start = (
            "                    if audio.size(1) >= self.segment_size:\n"
            "                        # BOLBOSH_PRO_MEL_START_PATCH\n"
            "                        max_start = max(0, mel.size(2) - frames_per_seg)\n"
            "                        mel_start = random.randint(0, max_start) if max_start > 0 else 0\n"
        )
        if old_mel_start not in source:
            raise SystemExit(f"Expected mel_start anchor not found in {path}")
        source = source.replace(old_mel_start, new_mel_start, 1)

    path.write_text(source, encoding="utf-8")
    print(f"[ok] Patched {path}")


def patch_train(path: Path) -> None:
    source = path.read_text(encoding="utf-8")

    # 3a. Generator/discriminator warm-start with optional optimizer/step reset
    if "BOLBOSH_PRO_BIGVGAN_WARMSTART_PATCH" not in source:
        old_ckpt = (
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
        )
        new_ckpt = (
            "    # BOLBOSH_PRO_BIGVGAN_WARMSTART_PATCH\n"
            '    reset_optim = os.environ.get("BIGVGAN_RESET_OPTIM", "0") == "1"\n'
            "    steps = 0\n"
            "    state_dict_do = None\n"
            "    last_epoch = -1\n"
            "    if cp_g is not None:\n"
            "        state_dict_g = load_checkpoint(cp_g, device)\n"
            '        generator.load_state_dict(state_dict_g["generator"])\n'
            '        print(f"[INFO] Loaded BigVGAN generator weights from: {cp_g}")\n'
            "    if cp_do is not None:\n"
            "        loaded_do = load_checkpoint(cp_do, device)\n"
            '        mpd.load_state_dict(loaded_do["mpd"])\n'
            '        mrd.load_state_dict(loaded_do["mrd"])\n'
            '        print(f"[INFO] Loaded BigVGAN discriminator weights from: {cp_do}")\n'
            "        if not reset_optim:\n"
            "            state_dict_do = loaded_do\n"
            '            steps = loaded_do["steps"] + 1\n'
            '            last_epoch = loaded_do["epoch"]\n'
            "        else:\n"
            '            print("[INFO] BIGVGAN_RESET_OPTIM=1: resetting steps/epoch/optimizers to 0")\n'
        )
        if old_ckpt not in source:
            raise SystemExit(f"Expected checkpoint load anchor not found in {path}")
        source = source.replace(old_ckpt, new_ckpt, 1)

    # 3b. Guard PESQ against rare short/edge utterance failures
    if "BOLBOSH_PRO_PESQ_GUARD_PATCH" not in source:
        old_pesq = '                    val_pesq_tot += pesq(16000, y_int_16k, y_g_hat_int_16k, "wb")\n'
        new_pesq = (
            "                    try:  # BOLBOSH_PRO_PESQ_GUARD_PATCH\n"
            '                        val_pesq_tot += pesq(16000, y_int_16k, y_g_hat_int_16k, "wb")\n'
            "                    except Exception as pesq_err:\n"
            '                        print(f"[WARNING] PESQ skipped: {pesq_err}")\n'
        )
        if old_pesq not in source:
            raise SystemExit(f"Expected PESQ anchor not found in {path}")
        source = source.replace(old_pesq, new_pesq, 1)

    # 3c. BIGVGAN_MAX_STEPS & deterministic g_final.pt emission
    if "BOLBOSH_PRO_MAX_STEPS_PATCH" not in source:
        old_step_end = (
            "            # BigVGAN-v2 learning rate scheduler is changed from epoch-level to step-level\n"
            "            scheduler_g.step()\n"
            "            scheduler_d.step()\n"
            "\n"
            "        if rank == 0:\n"
            "            print(\n"
            '                f"Time taken for epoch {epoch + 1} is {int(time.time() - start)} sec\\n"\n'
            "            )\n"
        )
        new_step_end = (
            "            # BigVGAN-v2 learning rate scheduler is changed from epoch-level to step-level\n"
            "            scheduler_g.step()\n"
            "            scheduler_d.step()\n"
            "\n"
            "            # BOLBOSH_PRO_MAX_STEPS_PATCH\n"
            '            max_steps = int(os.environ.get("BIGVGAN_MAX_STEPS", "0") or "0")\n'
            "            if max_steps > 0 and steps >= max_steps:\n"
            "                if rank == 0:\n"
            '                    final_path = f"{a.checkpoint_path}/g_final.pt"\n'
            "                    save_checkpoint(\n"
            "                        final_path,\n"
            "                        {\n"
            '                            "generator": (\n'
            '                                generator.module if h.num_gpus > 1 else generator\n'
            "                            ).state_dict()\n"
            "                        },\n"
            "                    )\n"
            '                    print(f"[INFO] Reached BIGVGAN_MAX_STEPS={max_steps}; saved {final_path}")\n'
            "                return\n"
            "\n"
            "        if rank == 0:\n"
            "            print(\n"
            '                f"Time taken for epoch {epoch + 1} is {int(time.time() - start)} sec\\n"\n'
            "            )\n"
            "\n"
            "    if rank == 0:\n"
            '        final_path = f"{a.checkpoint_path}/g_final.pt"\n'
            "        save_checkpoint(\n"
            "            final_path,\n"
            "            {\n"
            '                "generator": (\n'
            '                    generator.module if h.num_gpus > 1 else generator\n'
            "                ).state_dict()\n"
            "            },\n"
            "        )\n"
        )
        if old_step_end not in source:
            raise SystemExit(f"Expected step/epoch end anchor not found in {path}")
        source = source.replace(old_step_end, new_step_end, 1)

    path.write_text(source, encoding="utf-8")
    print(f"[ok] Patched {path}")


def apply_all(repo_dir: Path) -> None:
    repo = repo_dir.resolve()
    patch_utils(repo / "utils.py")
    patch_meldataset(repo / "meldataset.py")
    patch_train(repo / "train.py")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", type=Path, default=Path("/content/BigVGAN"))
    args = parser.parse_args()
    apply_all(args.repo_dir)


if __name__ == "__main__":
    main()
