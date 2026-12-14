#!/usr/bin/env python3
"""Prepare clean, commercial-safe CC BY 4.0 data from GAASH-Lab/Bolbosh for Bolbosh Pro.

Targets the Studio RASA speakers (422 Male, 423 Female) with optional clean
multi-speaker IndicVoices-R replay, applies audio hygiene (DC removal, 55 Hz
high-pass, dynamic RMS silence trimming, active-speech SNR/contrast gating,
loudness normalization, exact 256-sample hop alignment), and emits manifests
for both Matcha-TTS two-stage fine-tuning and BigVGAN v2 GTA vocoder tuning.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import subprocess
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

DATASET_ID = "GAASH-Lab/Bolbosh"
DATASET_REVISION = "88aef14aa30bca969b7bda49b056a2483f7fcde8"
SAMPLE_RATE = 22_050
HOP_SIZE = 256
STUDIO_SPEAKERS: tuple[int, ...] = (422, 423)

ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)
DIACRITIC_RE = re.compile(r"[\u064b-\u065f\u0670]")
VARIANTS = str.maketrans(
    {
        "ك": "ک",
        "ي": "ی",
        "ى": "ی",
        "أ": "ا",
        "إ": "ا",
        "ٱ": "ا",
    }
)
CONTROL_CHARS = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u061c", "\u200e", "\u200f"}


def normalize_bolbosh_text(value: object) -> str:
    """Canonicalize Perso-Arabic Kashmiri text while preserving vowel marks."""
    text = unicodedata.normalize("NFC", str(value or ""))
    text = "".join(ch for ch in text if ch not in CONTROL_CHARS and unicodedata.category(ch) != "Cf")
    text = text.translate(VARIANTS).replace("|", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return unicodedata.normalize("NFC", text)


def is_valid_kashmiri_text(text: str) -> bool:
    """Ensure text has valid word count and is predominantly Arabic-script Kashmiri."""
    if not text:
        return False
    words = text.split()
    if not (1 <= len(words) <= 80):
        return False
    letters = LETTER_RE.findall(text)
    if len(letters) < 2:
        return False
    return (len(ARABIC_RE.findall(text)) / len(letters)) >= 0.65


def _extract_audio_path_hint(row: dict[str, Any], audio_col: str | None) -> str:
    if audio_col and audio_col in row:
        val = row.get(audio_col)
        if isinstance(val, dict):
            return str(val.get("path") or "")
        if isinstance(val, str):
            return val
    for key in ("path", "filepath", "audio_filepath", "file", "id", "utterance_id"):
        if row.get(key):
            return str(row[key])
    return ""


def infer_speaker_id(
    row: dict[str, Any],
    speaker_col: str | None = None,
    audio_col: str | None = None,
) -> int | None:
    """Resolve Bolbosh speaker ID (0..423), prioritizing explicit columns then path hints."""
    candidate_cols = [speaker_col] if speaker_col else []
    for fallback_col in ("speaker_id", "speaker", "spk", "spk_id"):
        if fallback_col not in candidate_cols:
            candidate_cols.append(fallback_col)

    for col in candidate_cols:
        if not col or col not in row:
            continue
        raw = row.get(col)
        if raw is None:
            continue
        if isinstance(raw, bool):
            continue
        if isinstance(raw, (int, float)):
            idx = int(raw)
            if 0 <= idx <= 423:
                return idx
        text = str(raw).strip()
        if text.isdigit():
            idx = int(text)
            if 0 <= idx <= 423:
                return idx
        lowered = text.lower()
        if any(tag in lowered for tag in ("kas_m", "rasa_male", "speaker_422", "422")) or lowered in {
            "m",
            "male",
        }:
            return 422
        if any(tag in lowered for tag in ("kas_f", "rasa_female", "speaker_423", "423")) or lowered in {
            "f",
            "female",
        }:
            return 423

    hint = _extract_audio_path_hint(row, audio_col).upper()
    if "KAS_M_" in hint:
        return 422
    if "KAS_F_" in hint:
        return 423
    return None


def is_excluded_style(
    row: dict[str, Any],
    audio_col: str | None = None,
    excluded_styles: set[str] | None = None,
) -> bool:
    """Return True if row metadata or path matches an excluded expressive style."""
    if not excluded_styles:
        return False
    tokens = {s.strip().upper() for s in excluded_styles if s.strip()}
    if not tokens:
        return False
    fields = [
        _extract_audio_path_hint(row, audio_col),
        str(row.get("style") or ""),
        str(row.get("emotion") or ""),
        str(row.get("category") or ""),
    ]
    combined = " ".join(fields).upper()
    return any(re.search(rf"(?:^|[_\-\s/]){re.escape(tok)}(?:$|[_\-\s/.])", combined) for tok in tokens)


def align_length_to_hop(num_samples: int, hop_size: int = HOP_SIZE) -> int:
    """Return length <= num_samples (or padded >= hop_size) aligned to exact hop multiple."""
    if num_samples <= hop_size:
        return hop_size
    return (num_samples // hop_size) * hop_size


def stable_split(text: str, audio_digest: str) -> str:
    """Deterministic split based on transcript + audio digest hash (no utterance leakage)."""
    bucket = int(hashlib.sha256(f"{text}\0{audio_digest}".encode("utf-8")).hexdigest()[:8], 16) % 100
    if bucket < 3:
        return "test"
    if bucket < 8:
        return "val"
    return "train"


def _decode_audio_bytes(audio_obj: Any) -> tuple[Any, int]:
    import numpy as np
    import soundfile as sf

    if isinstance(audio_obj, dict):
        raw = audio_obj.get("bytes")
        path = audio_obj.get("path")
        if raw is not None:
            if isinstance(raw, memoryview):
                raw = raw.tobytes()
            try:
                audio, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=False)
                return np.asarray(audio, dtype=np.float32), int(sr)
            except Exception:
                proc = subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-i",
                        "pipe:0",
                        "-ac",
                        "1",
                        "-ar",
                        str(SAMPLE_RATE),
                        "-f",
                        "f32le",
                        "pipe:1",
                    ],
                    input=raw,
                    capture_output=True,
                    check=True,
                )
                return np.frombuffer(proc.stdout, dtype="<f4").copy(), SAMPLE_RATE
        if path:
            audio, sr = sf.read(path, dtype="float32", always_2d=False)
            return np.asarray(audio, dtype=np.float32), int(sr)
    raise ValueError("missing_audio")


def process_waveform(
    audio: Any,
    source_rate: int,
    min_seconds: float = 1.2,
    max_seconds: float = 16.0,
    target_rms: float = 0.10,
    peak_limit: float = 0.891,
    min_contrast_db: float = 6.0,
) -> tuple[Any, float, float]:
    """Apply audio hygiene and return (cleaned_audio_22k, duration_sec, contrast_db).

    Steps:
      1. Mono fold-down, finiteness check, polyphase resample to 22,050 Hz.
      2. DC removal + 4th-order Butterworth high-pass at 55 Hz.
      3. Dynamic RMS silence trim (top_db=42) with 60 ms boundary padding.
      4. Duration + active-speech contrast gating.
      5. RMS normalization (~ -20 dBFS) + soft peak limiting (-1 dBFS).
      6. Trim/pad length to an exact multiple of HOP_SIZE (256 samples).
    """
    import math
    import numpy as np
    from scipy.signal import butter, resample_poly, sosfiltfilt

    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    if arr.size == 0 or not np.isfinite(arr).all():
        raise ValueError("invalid_or_empty_audio")
    if float(np.max(np.abs(arr))) < 1e-4:
        raise ValueError("silent_input")

    if source_rate != SAMPLE_RATE:
        g = math.gcd(int(source_rate), SAMPLE_RATE)
        arr = resample_poly(arr, SAMPLE_RATE // g, int(source_rate) // g).astype(np.float32)

    # DC offset removal & gentle 55 Hz rumble filter
    arr = arr - float(np.mean(arr))
    if len(arr) > 64:
        sos = butter(4, 55.0, btype="highpass", fs=SAMPLE_RATE, output="sos")
        arr = sosfiltfilt(sos, arr).astype(np.float32)

    # Dynamic RMS silence trimming (20 ms frames, 5 ms hop)
    frame_len = int(0.020 * SAMPLE_RATE)
    hop_len = int(0.005 * SAMPLE_RATE)
    if len(arr) >= frame_len:
        n_frames = 1 + (len(arr) - frame_len) // hop_len
        frames = np.lib.stride_tricks.sliding_window_view(arr, frame_len)[::hop_len][:n_frames]
        frame_rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
        ref_rms = float(np.percentile(frame_rms, 98))
        if ref_rms < 1e-4:
            raise ValueError("silent_after_filter")
        thresh = ref_rms * (10.0 ** (-42.0 / 20.0))
        active = np.where(frame_rms >= thresh)[0]
        if active.size == 0:
            raise ValueError("no_active_speech")
        pad = int(0.060 * SAMPLE_RATE)
        start = max(0, int(active[0]) * hop_len - pad)
        end = min(len(arr), int(active[-1]) * hop_len + frame_len + pad)
        arr = arr[start:end]

    duration = len(arr) / SAMPLE_RATE
    if duration < min_seconds or duration > max_seconds:
        raise ValueError("duration_out_of_range")

    # Active-speech contrast (90th percentile frame RMS vs 15th percentile floor)
    if len(arr) >= frame_len:
        n_frames = 1 + (len(arr) - frame_len) // hop_len
        frames = np.lib.stride_tricks.sliding_window_view(arr, frame_len)[::hop_len][:n_frames]
        frame_rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
        p90 = float(np.percentile(frame_rms, 90))
        p15 = float(np.percentile(frame_rms, 15))
        contrast_db = 20.0 * math.log10(max(p90, 1e-9) / max(p15, 1e-7))
    else:
        contrast_db = 20.0
    if contrast_db < min_contrast_db:
        raise ValueError("low_snr_or_flat_noise")

    # Active-speech RMS normalization + soft peak ceiling
    active_mask = np.abs(arr) >= (0.02 * float(np.max(np.abs(arr))))
    active_rms = float(np.sqrt(np.mean(arr[active_mask] ** 2))) if np.any(active_mask) else 0.0
    if active_rms < 1e-4:
        raise ValueError("silent_active_region")
    gain = min(target_rms / active_rms, 12.0)
    arr = arr * gain

    peak = float(np.max(np.abs(arr)))
    if peak > peak_limit:
        # Soft-knee limiter above 0.8 * peak_limit to preserve natural dynamics
        knee = 0.8 * peak_limit
        over = np.abs(arr) > knee
        arr = np.where(
            over,
            np.sign(arr) * (knee + (peak_limit - knee) * np.tanh((np.abs(arr) - knee) / max(peak_limit - knee, 1e-4))),
            arr,
        )
        max_after = float(np.max(np.abs(arr)))
        if max_after > peak_limit:
            arr = arr * (peak_limit / max_after)

    # Exact hop-size alignment (256 samples) so Bolbosh & BigVGAN GTA stay sample-exact
    aligned = align_length_to_hop(len(arr), HOP_SIZE)
    if len(arr) >= aligned:
        arr = arr[:aligned]
    else:
        arr = np.pad(arr, (0, aligned - len(arr)), mode="constant")
    if len(arr) / SAMPLE_RATE < min_seconds:
        raise ValueError("duration_out_of_range")

    return arr.astype(np.float32), float(len(arr) / SAMPLE_RATE), round(contrast_db, 2)


def _detect_columns(column_names: list[str]) -> tuple[str | None, str | None, str | None]:
    audio_col = next((c for c in ("audio", "audio_filepath", "wav") if c in column_names), None)
    text_col = next((c for c in ("text", "normalized", "transcript", "sentence") if c in column_names), None)
    speaker_col = next(
        (c for c in ("speaker_id", "speaker", "spk_id", "spk") if c in column_names), None
    )
    return audio_col, text_col, speaker_col


def prepare_dataset(args: argparse.Namespace) -> dict[str, Any]:
    import shutil
    import numpy as np
    import soundfile as sf
    from datasets import Audio, load_dataset

    output = args.output.resolve()
    wav_dir = output / "wavs"
    replay_pool_dir = output / "wavs_replay_pool"
    wav_dir.mkdir(parents=True, exist_ok=True)
    replay_pool_dir.mkdir(parents=True, exist_ok=True)

    studio_set = {int(s.strip()) for s in args.studio_speakers.split(",") if s.strip()}
    excluded_styles = {s.strip() for s in args.exclude_styles.split(",") if s.strip()}
    max_replay_pool = args.max_replay_pool
    if args.max_studio_clips:
        max_replay_pool = min(
            max_replay_pool,
            max(100, int(args.max_studio_clips * max(args.replay_ratio, 0.0) * 2)),
        )

    studio_candidates: list[dict[str, Any]] = []
    replay_candidates: list[dict[str, Any]] = []
    rejections: Counter[str] = Counter()
    seen_hashes: set[str] = set()
    speaker_raw_counts: Counter[str] = Counter()
    clip_counter = 0

    def iter_hf_splits():
        for rev in (args.revision, "main"):
            rev_loaded = False
            # Never ingest held-out "test" split into training/validation preparation.
            for split_name in ("train", "validation", "val"):
                try:
                    ds = load_dataset(
                        args.dataset_id,
                        split=split_name,
                        streaming=args.streaming,
                        revision=rev,
                    )
                    rev_loaded = True
                    yield split_name, rev, ds
                except Exception as exc:
                    print(f"[info] skip {args.dataset_id} split={split_name} rev={rev}: {type(exc).__name__}")
            if rev_loaded:
                break

    loaded_any = False
    for split_name, rev, ds in iter_hf_splits():
        loaded_any = True
        cols = list(ds.column_names)
        audio_col, text_col, speaker_col = _detect_columns(cols)
        print(f"[load] split={split_name} rev={rev} cols={cols} -> audio={audio_col} text={text_col} spk={speaker_col}")
        if not audio_col or not text_col:
            raise SystemExit(f"Missing required audio/text columns in {args.dataset_id}: {cols}")
        ds = ds.cast_column(audio_col, Audio(decode=False))

        for row in ds:
            if args.max_studio_clips and len(studio_candidates) >= args.max_studio_clips and (
                args.replay_ratio <= 0 or len(replay_candidates) >= max_replay_pool
            ):
                break
            spk = infer_speaker_id(row, speaker_col=speaker_col, audio_col=audio_col)
            speaker_raw_counts[str(spk)] += 1
            if spk is None:
                rejections["missing_speaker_id"] += 1
                continue
            is_studio = spk in studio_set
            if not is_studio and args.replay_ratio <= 0:
                rejections["non_studio_skipped"] += 1
                continue
            if is_studio and args.max_studio_clips and len(studio_candidates) >= args.max_studio_clips:
                rejections["studio_cap_reached"] += 1
                continue
            if not is_studio and len(replay_candidates) >= max_replay_pool:
                rejections["replay_pool_full"] += 1
                continue
            if is_excluded_style(row, audio_col=audio_col, excluded_styles=excluded_styles):
                rejections["excluded_style"] += 1
                continue

            text = normalize_bolbosh_text(row.get(text_col))
            if not is_valid_kashmiri_text(text):
                rejections["invalid_text"] += 1
                continue

            try:
                raw_audio, raw_sr = _decode_audio_bytes(row.get(audio_col))
                clean_audio, duration, contrast_db = process_waveform(
                    raw_audio,
                    raw_sr,
                    min_seconds=args.min_seconds,
                    max_seconds=args.max_seconds,
                    min_contrast_db=args.min_contrast_db,
                )
            except Exception as exc:
                rejections[str(exc) if isinstance(exc, ValueError) else "decode_error"] += 1
                continue

            audio_digest = hashlib.sha256(clean_audio.tobytes()).hexdigest()
            dedup_key = f"{spk}:{text}:{audio_digest[:16]}"
            if dedup_key in seen_hashes:
                rejections["duplicate"] += 1
                continue
            seen_hashes.add(dedup_key)

            stem = f"bolbosh_{'s' if is_studio else 'r'}_{spk:03d}_{clip_counter:05d}"
            clip_counter += 1
            target_dir = wav_dir if is_studio else replay_pool_dir
            wav_path = target_dir / f"{stem}.wav"
            sf.write(wav_path, np.clip(clean_audio, -1.0, 1.0), SAMPLE_RATE, subtype="PCM_16")

            item = {
                "stem": stem,
                "wav_path": wav_path,
                "speaker": spk,
                "is_studio": is_studio,
                "text": text,
                "duration": duration,
                "contrast_db": contrast_db,
                "digest": audio_digest,
                "has_diacritics": bool(DIACRITIC_RE.search(text)),
            }
            if is_studio:
                studio_candidates.append(item)
            else:
                replay_candidates.append(item)

            if args.max_total_clips and (len(studio_candidates) + len(replay_candidates)) >= args.max_total_clips:
                break
        if args.max_total_clips and (len(studio_candidates) + len(replay_candidates)) >= args.max_total_clips:
            break

    if not loaded_any or not studio_candidates:
        shutil.rmtree(replay_pool_dir, ignore_errors=True)
        raise SystemExit(f"No studio utterances collected from {args.dataset_id}. Rejections: {dict(rejections)}")

    # Sort replay candidates by highest contrast/cleanliness, move winners to wav_dir, and delete pool
    replay_target = int(len(studio_candidates) * max(0.0, args.replay_ratio))
    replay_candidates.sort(key=lambda x: x["contrast_db"], reverse=True)
    selected_replay = replay_candidates[:replay_target]
    for item in selected_replay:
        dest = wav_dir / f"{item['stem']}.wav"
        shutil.move(str(item["wav_path"]), str(dest))
        item["wav_path"] = dest
    shutil.rmtree(replay_pool_dir, ignore_errors=True)

    selected = studio_candidates + selected_replay

    splits: dict[str, list[str]] = {"train": [], "val": [], "test": []}
    studio_splits: dict[str, list[str]] = {"train": [], "val": []}
    bigvgan_splits: dict[str, list[str]] = {"train": [], "val": []}
    accepted_by_speaker: Counter[str] = Counter()
    durations: list[float] = []
    diacritic_count = 0

    for item in selected:
        stem = item["stem"]
        wav_path = item["wav_path"]
        split = stable_split(item["text"], item["digest"])
        line = f"{wav_path}|{item['speaker']}|{item['text']}"
        splits[split].append(line)
        if item["is_studio"] and split in studio_splits:
            studio_splits[split].append(line)
            bigvgan_splits[split].append(f"{stem}|{item['text']}")
        accepted_by_speaker[str(item["speaker"])] += 1
        durations.append(item["duration"])
        if item["has_diacritics"]:
            diacritic_count += 1

    for split_name, lines in splits.items():
        (output / f"{split_name}.txt").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    for split_name, lines in studio_splits.items():
        (output / f"studio-{split_name}.txt").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    for split_name, lines in bigvgan_splits.items():
        (output / f"bigvgan-{split_name}.txt").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    if args.repo_dir:
        data_dir = args.repo_dir.resolve() / "data" / "Kashmiri"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "train.txt").write_text((output / "train.txt").read_text(encoding="utf-8"), encoding="utf-8")
        (data_dir / "val.txt").write_text((output / "val.txt").read_text(encoding="utf-8"), encoding="utf-8")

    report = {
        "dataset": args.dataset_id,
        "revision": args.revision,
        "license": "CC BY 4.0",
        "commercialUse": True,
        "sampleRate": SAMPLE_RATE,
        "hopSize": HOP_SIZE,
        "studioSpeakers": sorted(studio_set),
        "replayRatioTarget": args.replay_ratio,
        "studioAccepted": len(studio_candidates),
        "replayAccepted": len(selected_replay),
        "totalAccepted": len(selected),
        "hours": round(sum(durations) / 3600.0, 3),
        "diacriticCoverageRatio": round(diacritic_count / max(1, len(selected)), 4),
        "splits": {k: len(v) for k, v in splits.items()},
        "studioSplits": {k: len(v) for k, v in studio_splits.items()},
        "acceptedBySpeaker": dict(accepted_by_speaker.most_common(15)),
        "rawSpeakersSeen": dict(speaker_raw_counts.most_common(15)),
        "rejections": dict(rejections),
    }
    (output / "preparation-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-id", default=DATASET_ID)
    parser.add_argument("--revision", default=DATASET_REVISION)
    parser.add_argument("--output", type=Path, default=Path("/content/bolbosh-pro-data"))
    parser.add_argument("--repo-dir", type=Path, default=None, help="Bolbosh repository root")
    parser.add_argument("--studio-speakers", default="422,423")
    parser.add_argument("--replay-ratio", type=float, default=0.15)
    parser.add_argument("--max-replay-pool", type=int, default=3000)
    parser.add_argument("--exclude-styles", default="")
    parser.add_argument("--min-seconds", type=float, default=1.2)
    parser.add_argument("--max-seconds", type=float, default=16.0)
    parser.add_argument("--min-contrast-db", type=float, default=6.0)
    parser.add_argument("--max-studio-clips", type=int, default=0, help="0 keeps all studio clips")
    parser.add_argument("--max-total-clips", type=int, default=0, help="0 keeps all selected clips")
    parser.add_argument("--no-streaming", dest="streaming", action="store_false")
    parser.set_defaults(streaming=True)
    prepare_dataset(parser.parse_args())


if __name__ == "__main__":
    main()
