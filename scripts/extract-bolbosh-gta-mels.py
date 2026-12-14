#!/usr/bin/env python3
"""Extract Ground-Truth-Aligned (GTA) mel spectrograms from a fine-tuned Bolbosh checkpoint.

Using Bolbosh's encoder + MAS alignment + flow-matching decoder (teacher-forced
durations from the ground-truth audio) generates mel spectrograms in the exact
distribution BigVGAN v2 sees during Bolbosh Pro inference, removing train/inference
mel mismatch during vocoder fine-tuning.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any


def parse_filelist_grouped(paths: list[Path]) -> tuple[list[tuple[Path, int, str]], list[list[tuple[str, str]]]]:
    entries: list[tuple[Path, int, str]] = []
    grouped: list[list[tuple[str, str]]] = []
    seen_stems: set[str] = set()
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(f"Filelist not found: {path}")
        group: list[tuple[str, str]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            wav_str, spk_str, text = line.split("|", 2)
            wav_path = Path(wav_str)
            group.append((wav_path.stem, text))
            if wav_path.stem in seen_stems:
                continue
            seen_stems.add(wav_path.stem)
            entries.append((wav_path, int(spk_str), text))
        grouped.append(group)
    return entries, grouped


def extract_gta_mels(args: argparse.Namespace) -> dict[str, Any]:
    import numpy as np
    import soundfile as sf
    import torch

    bolbosh_repo = args.bolbosh_repo.resolve()
    if str(bolbosh_repo) not in sys.path:
        sys.path.insert(0, str(bolbosh_repo))

    import matcha.utils.monotonic_align as monotonic_align
    from matcha.models.matcha_tts import MatchaTTS
    from matcha.text import text_to_sequence
    from matcha.utils.audio import mel_spectrogram
    from matcha.utils.model import denormalize, fix_len_compatibility, normalize, sequence_mask
    from matcha.utils.utils import intersperse

    device = torch.device(args.device or ("cuda" if torch.cuda.is_available() else "cpu"))
    print(f"[info] Loading Matcha checkpoint {args.checkpoint} on {device}")
    model = MatchaTTS.load_from_checkpoint(
        str(args.checkpoint), map_location=device, weights_only=False
    ).eval()

    output_dir = args.output_mels_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    entries, grouped = parse_filelist_grouped(args.filelists)
    if args.max_clips > 0:
        entries = entries[: args.max_clips]
    if not entries:
        raise SystemExit("No entries found in provided filelists")

    processed = 0
    skipped_existing = 0
    failed: list[dict[str, str]] = []
    l1_diffs: list[float] = []
    verified_stems: set[str] = set()

    n_fft = 1024
    n_mels = 80
    sample_rate = 22050
    hop_size = 256
    win_size = 1024
    f_min = 0
    f_max = 8000

    for idx, (wav_path, spk_id, text) in enumerate(entries, 1):
        out_path = output_dir / f"{wav_path.stem}.npy"
        if out_path.is_file() and not args.overwrite:
            skipped_existing += 1
            verified_stems.add(wav_path.stem)
            continue
        try:
            audio, sr = sf.read(wav_path, dtype="float32", always_2d=False)
            if audio.ndim == 2:
                audio = audio.mean(axis=1)
            if sr != sample_rate:
                raise ValueError(f"Expected {sample_rate} Hz WAV, got {sr} Hz: {wav_path}")
            remainder = len(audio) % hop_size
            if remainder != 0:
                audio = audio[: len(audio) - remainder]
                sf.write(wav_path, audio, sample_rate, subtype="PCM_16")
            if len(audio) < hop_size:
                raise ValueError(f"Audio too short after alignment: {wav_path}")

            audio_t = torch.from_numpy(audio).unsqueeze(0).to(device)
            with torch.inference_mode():
                gt_denorm = mel_spectrogram(
                    audio_t,
                    n_fft,
                    n_mels,
                    sample_rate,
                    hop_size,
                    win_size,
                    f_min,
                    f_max,
                    center=False,
                )  # [1, 80, T_mel]
                y = normalize(gt_denorm, model.mel_mean, model.mel_std)
                t_mel = y.shape[-1]

                seq, _ = text_to_sequence(text, ["basic_cleaners"])
                if not seq:
                    raise ValueError(f"Empty encoded sequence for text: {text!r}")
                x = torch.tensor(intersperse(seq, 0), dtype=torch.long, device=device).unsqueeze(0)
                x_lengths = torch.tensor([x.shape[-1]], dtype=torch.long, device=device)
                y_lengths = torch.tensor([t_mel], dtype=torch.long, device=device)

                spks_emb = (
                    model.spk_emb(torch.tensor([spk_id], dtype=torch.long, device=device))
                    if getattr(model, "n_spks", 1) > 1
                    else None
                )

                mu_x, _, x_mask = model.encoder(x, x_lengths, spks_emb)
                y_mask = sequence_mask(y_lengths, t_mel).unsqueeze(1).to(x_mask)
                attn_mask = x_mask.unsqueeze(-1) * y_mask.unsqueeze(2)

                const = -0.5 * math.log(2.0 * math.pi) * model.n_feats
                factor = -0.5 * torch.ones(mu_x.shape, dtype=mu_x.dtype, device=mu_x.device)
                y_square = torch.matmul(factor.transpose(1, 2), y**2)
                y_mu_double = torch.matmul(2.0 * (factor * mu_x).transpose(1, 2), y)
                mu_square = torch.sum(factor * (mu_x**2), 1).unsqueeze(-1)
                log_prior = y_square - y_mu_double + mu_square + const

                attn = monotonic_align.maximum_path(log_prior, attn_mask.squeeze(1))
                mu_y = torch.matmul(attn.transpose(1, 2), mu_x.transpose(1, 2)).transpose(1, 2)

                t_pad = int(fix_len_compatibility(t_mel))
                if t_pad > t_mel:
                    pad_frames = t_pad - t_mel
                    mu_y_pad = torch.nn.functional.pad(mu_y, (0, pad_frames))
                    y_mask_pad = torch.nn.functional.pad(y_mask, (0, pad_frames))
                else:
                    mu_y_pad = mu_y
                    y_mask_pad = y_mask

                decoder_out = model.decoder(
                    mu_y_pad,
                    y_mask_pad,
                    n_timesteps=args.steps,
                    temperature=args.temperature,
                    spks=spks_emb,
                )[:, :, :t_mel]
                gta_denorm = denormalize(decoder_out, model.mel_mean, model.mel_std)

                gta_np = gta_denorm.squeeze(0).float().cpu().numpy()
                gt_np = gt_denorm.squeeze(0).float().cpu().numpy()

            if gta_np.shape != (n_mels, t_mel) or not np.isfinite(gta_np).all():
                raise ValueError(f"Invalid GTA shape or non-finite values: {gta_np.shape}")

            l1_diffs.append(float(np.mean(np.abs(gta_np - gt_np))))
            tmp_path = out_path.with_suffix(".tmp.npy")
            np.save(tmp_path, gta_np.astype(np.float32))
            tmp_path.replace(out_path)
            verified_stems.add(wav_path.stem)
            processed += 1
            if processed % 250 == 0 or idx == len(entries):
                print(
                    f"[progress] {idx}/{len(entries)} processed={processed} skipped={skipped_existing} "
                    f"mean_mel_l1={sum(l1_diffs)/len(l1_diffs):.4f}"
                )
        except Exception as exc:
            failed.append({"wav": str(wav_path), "error": repr(exc)})

    first_parent = args.filelists[0].resolve().parent
    if args.write_bigvgan_lists is not None:
        lists_dir = args.write_bigvgan_lists.resolve()
    elif (first_parent / "bigvgan-train.txt").is_file() or (first_parent / "bigvgan-val.txt").is_file():
        lists_dir = first_parent
    else:
        lists_dir = output_dir
    lists_dir.mkdir(parents=True, exist_ok=True)

    train_lines = [f"{stem}|{text}" for stem, text in grouped[0] if stem in verified_stems]
    (lists_dir / "bigvgan-gta-train.txt").write_text(
        "\n".join(train_lines) + ("\n" if train_lines else ""), encoding="utf-8"
    )
    val_lines: list[str] = []
    if len(grouped) >= 2:
        val_lines = [f"{stem}|{text}" for stem, text in grouped[1] if stem in verified_stems]
        (lists_dir / "bigvgan-gta-val.txt").write_text(
            "\n".join(val_lines) + ("\n" if val_lines else ""), encoding="utf-8"
        )

    report = {
        "checkpoint": str(args.checkpoint),
        "steps": args.steps,
        "temperature": args.temperature,
        "totalEntries": len(entries),
        "processed": processed,
        "skippedExisting": skipped_existing,
        "verifiedStems": len(verified_stems),
        "bigvganTrainCount": len(train_lines),
        "bigvganValCount": len(val_lines),
        "listsDir": str(lists_dir),
        "failedCount": len(failed),
        "failedExamples": failed[:20],
        "meanMelL1VsGroundTruth": round(sum(l1_diffs) / len(l1_diffs), 5) if l1_diffs else None,
        "outputMelsDir": str(output_dir),
    }
    report_path = output_dir / "gta-report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    if processed + skipped_existing == 0:
        raise SystemExit("No GTA mels were produced")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bolbosh-repo", type=Path, default=Path("/content/Bolbosh"))
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--filelists", nargs="+", type=Path, required=True)
    parser.add_argument("--output-mels-dir", type=Path, default=Path("/content/bolbosh-pro-data/gta_mels"))
    parser.add_argument("--write-bigvgan-lists", type=Path, default=None)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--temperature", type=float, default=0.667)
    parser.add_argument("--device", default="")
    parser.add_argument("--max-clips", type=int, default=0)
    parser.add_argument("--overwrite", action="store_true")
    extract_gta_mels(parser.parse_args())


if __name__ == "__main__":
    main()
