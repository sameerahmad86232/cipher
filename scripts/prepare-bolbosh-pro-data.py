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


def classify_by_centroids(
    cos_m: float,
    cos_f: float,
    male_thr: float,
    female_thr: float,
    margin: float = 0.08,
) -> int | None:
    """Classify an utterance to Studio RASA Male (422) or Female (423) using cosine thresholds."""
    if cos_m >= male_thr and (cos_m - cos_f) >= margin:
        return 422
    if cos_f >= female_thr and (cos_f - cos_m) >= margin:
        return 423
    return None


def compute_centroid_thresholds(
    inter_cos: float,
    male_sims: list[float],
    female_sims: list[float],
) -> tuple[float, float, dict[str, float]]:
    """Validate Male/Female centroid separation and derive adaptive cosine thresholds."""
    if not male_sims or not female_sims:
        raise ValueError("Insufficient similarity samples to compute centroid thresholds")

    male_sorted = sorted(float(x) for x in male_sims)
    female_sorted = sorted(float(x) for x in female_sims)
    male_intra = sum(male_sorted) / len(male_sorted)
    female_intra = sum(female_sorted) / len(female_sorted)
    male_p10 = male_sorted[int(0.10 * (len(male_sorted) - 1))]
    female_p10 = female_sorted[int(0.10 * (len(female_sorted) - 1))]
    inter = float(inter_cos)
    separation = min(male_intra, female_intra) - inter

    if inter >= 0.92 or separation < 0.08:
        raise ValueError(
            f"RASA Male/Female centroids not separated: inter_cos={inter:.3f}, "
            f"male_intra={male_intra:.3f}, female_intra={female_intra:.3f}, "
            f"separation={separation:.3f}"
        )

    male_thr = min(male_intra - 0.02, max(0.75, inter + 0.04, min(0.88, male_p10 - 0.02)))
    female_thr = min(female_intra - 0.02, max(0.75, inter + 0.04, min(0.88, female_p10 - 0.02)))
    stats = {
        "interCos": round(inter, 4),
        "separation": round(separation, 4),
        "maleIntraCos": round(male_intra, 4),
        "femaleIntraCos": round(female_intra, 4),
        "maleP10": round(male_p10, 4),
        "femaleP10": round(female_p10, 4),
        "maleThr": round(male_thr, 4),
        "femaleThr": round(female_thr, 4),
    }
    return male_thr, female_thr, stats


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


def _extract_f0_median(y_22k: Any, sample_rate: int = SAMPLE_RATE) -> float | None:
    import librosa
    import numpy as np

    if len(y_22k) < 2048:
        return None
    f0 = librosa.yin(y_22k, fmin=60.0, fmax=400.0, sr=sample_rate, frame_length=2048, hop_length=512)
    rms = librosa.feature.rms(y=y_22k, frame_length=2048, hop_length=512)[0]
    n = min(len(f0), len(rms))
    f0, rms = f0[:n], rms[:n]
    peak_rms = float(np.max(rms)) if n else 0.0
    voiced = f0[(rms >= 0.15 * peak_rms) & (f0 >= 65.0) & (f0 <= 380.0)]
    if voiced.size < 5:
        return None
    return float(np.median(voiced))


def _compute_wavlm_embedding(feat_extractor: Any, wavlm_model: Any, y_22k: Any, device: Any) -> Any:
    import numpy as np
    import torch
    from scipy.signal import resample_poly

    # 22050 -> 16000 exact ratio 320 / 441
    y_16k = resample_poly(y_22k, 320, 441).astype(np.float32)
    inputs = feat_extractor(y_16k, sampling_rate=16000, return_tensors="pt", padding=False)
    input_values = inputs.input_values.to(device)
    with torch.inference_mode():
        emb = wavlm_model(input_values=input_values).embeddings.squeeze(0)
    vec = emb.float().cpu().numpy()
    norm = float(np.linalg.norm(vec))
    return (vec / max(norm, 1e-8)).astype(np.float32)


def _write_manifests_and_report(
    args: argparse.Namespace,
    output: Path,
    splits: dict[str, list[str]],
    studio_splits: dict[str, list[str]],
    bigvgan_splits: dict[str, list[str]],
    report: dict[str, Any],
) -> dict[str, Any]:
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

    (output / "preparation-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def prepare_dataset_centroid(
    args: argparse.Namespace,
    revision: str,
    all_files: list[str],
) -> dict[str, Any]:
    """Curate Studio RASA 422/423 speakers from speakerless Bolbosh parquet shards via F0 + WavLM centroids."""
    import gc
    import shutil
    import numpy as np
    import pyarrow.parquet as pq
    import soundfile as sf
    import torch
    from huggingface_hub import hf_hub_download
    from transformers import AutoModelForAudioXVector, Wav2Vec2FeatureExtractor

    output = args.output.resolve()
    wav_dir = output / "wavs"
    tmp_shards = output / "tmp_shards"
    replay_pool_dir = output / "wavs_replay_pool"
    wav_dir.mkdir(parents=True, exist_ok=True)
    for stale_wav in wav_dir.glob("bolbosh_*.wav"):
        stale_wav.unlink(missing_ok=True)
    tmp_shards.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(replay_pool_dir, ignore_errors=True)
    replay_pool_dir.mkdir(parents=True, exist_ok=True)

    val_shards = sorted(f for f in all_files if f.startswith("data/validation-") and f.endswith(".parquet"))
    train_shards = sorted(f for f in all_files if f.startswith("data/train-") and f.endswith(".parquet"))
    if not val_shards or not train_shards:
        raise SystemExit(f"Missing validation/train parquet shards in {args.dataset_id}: val={len(val_shards)} train={len(train_shards)}")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    wavlm_id = "microsoft/wavlm-base-plus-sv"
    print(f"[centroid] Loading {wavlm_id} on {device} (val_shards={len(val_shards)}, train_shards={len(train_shards)})")
    feat_extractor = Wav2Vec2FeatureExtractor.from_pretrained(wavlm_id)
    wavlm_model = AutoModelForAudioXVector.from_pretrained(wavlm_id).to(device).eval()

    rejections: Counter[str] = Counter()
    seen_hashes: set[str] = set()
    val_candidates: list[dict[str, Any]] = []
    clip_counter = 0

    # Pass 1: Validation shards (100% Studio RASA Male 422 & Female 423)
    for shard_name in val_shards:
        shard_path = Path(
            hf_hub_download(
                args.dataset_id,
                repo_type="dataset",
                filename=shard_name,
                revision=revision,
                local_dir=str(tmp_shards),
            )
        )
        try:
            pq_file = pq.ParquetFile(shard_path)
            for batch in pq_file.iter_batches(batch_size=32, columns=["audio", "text"]):
                for row in batch.to_pylist():
                    text = normalize_bolbosh_text(row.get("text"))
                    if not is_valid_kashmiri_text(text):
                        rejections["val_invalid_text"] += 1
                        continue
                    try:
                        raw_audio, raw_sr = _decode_audio_bytes(row.get("audio"))
                        clean_audio, duration, contrast_db = process_waveform(
                            raw_audio,
                            raw_sr,
                            min_seconds=args.min_seconds,
                            max_seconds=args.max_seconds,
                            min_contrast_db=args.min_contrast_db,
                        )
                    except Exception as exc:
                        rejections[f"val_{exc if isinstance(exc, ValueError) else 'decode_error'}"] += 1
                        continue

                    audio_digest = hashlib.sha256(clean_audio.tobytes()).hexdigest()
                    dedup_key = f"val:{text}:{audio_digest[:16]}"
                    if dedup_key in seen_hashes:
                        rejections["val_duplicate"] += 1
                        continue
                    seen_hashes.add(dedup_key)

                    f0 = _extract_f0_median(clean_audio, SAMPLE_RATE)
                    emb = _compute_wavlm_embedding(feat_extractor, wavlm_model, clean_audio, device)
                    stem = f"bolbosh_v_{clip_counter:05d}"
                    clip_counter += 1
                    wav_path = wav_dir / f"{stem}.wav"
                    sf.write(wav_path, np.clip(clean_audio, -1.0, 1.0), SAMPLE_RATE, subtype="PCM_16")
                    val_candidates.append(
                        {
                            "stem": stem,
                            "wav_path": wav_path,
                            "text": text,
                            "f0": f0,
                            "emb": emb,
                            "duration": duration,
                            "contrast_db": contrast_db,
                            "digest": audio_digest,
                            "has_diacritics": bool(DIACRITIC_RE.search(text)),
                        }
                    )
        finally:
            shard_path.unlink(missing_ok=True)
    shutil.rmtree(tmp_shards, ignore_errors=True)
    tmp_shards.mkdir(parents=True, exist_ok=True)

    male_seed = sorted(
        [c for c in val_candidates if c["f0"] is not None and c["f0"] < 155.0],
        key=lambda x: x["contrast_db"],
        reverse=True,
    )[:150]
    female_seed = sorted(
        [c for c in val_candidates if c["f0"] is not None and c["f0"] > 175.0],
        key=lambda x: x["contrast_db"],
        reverse=True,
    )[:150]
    if len(male_seed) < 25 or len(female_seed) < 25:
        raise SystemExit(
            f"Insufficient F0-separated RASA seeds in validation split: male={len(male_seed)} female={len(female_seed)}"
        )

    male_embs = np.stack([c["emb"] for c in male_seed], axis=0)
    female_embs = np.stack([c["emb"] for c in female_seed], axis=0)
    male_c0 = male_embs.mean(axis=0)
    male_c0 = male_c0 / max(float(np.linalg.norm(male_c0)), 1e-8)
    female_c0 = female_embs.mean(axis=0)
    female_c0 = female_c0 / max(float(np.linalg.norm(female_c0)), 1e-8)

    male_refined = sorted(
        [c for c in val_candidates if float(np.dot(c["emb"], male_c0) - np.dot(c["emb"], female_c0)) > 0.0],
        key=lambda c: float(np.dot(c["emb"], male_c0) - np.dot(c["emb"], female_c0)),
        reverse=True,
    )[:250]
    female_refined = sorted(
        [c for c in val_candidates if float(np.dot(c["emb"], female_c0) - np.dot(c["emb"], male_c0)) > 0.0],
        key=lambda c: float(np.dot(c["emb"], female_c0) - np.dot(c["emb"], male_c0)),
        reverse=True,
    )[:250]
    if len(male_refined) < 25 or len(female_refined) < 25:
        raise SystemExit(
            f"Insufficient refined RASA centroids in validation split: male={len(male_refined)} female={len(female_refined)}"
        )

    male_embs = np.stack([c["emb"] for c in male_refined], axis=0)
    female_embs = np.stack([c["emb"] for c in female_refined], axis=0)
    male_centroid = male_embs.mean(axis=0)
    male_centroid = male_centroid / max(float(np.linalg.norm(male_centroid)), 1e-8)
    female_centroid = female_embs.mean(axis=0)
    female_centroid = female_centroid / max(float(np.linalg.norm(female_centroid)), 1e-8)

    inter_cos = float(np.dot(male_centroid, female_centroid))
    all_male_sims: list[float] = []
    all_female_sims: list[float] = []
    for c in val_candidates:
        cos_m = float(np.dot(c["emb"], male_centroid))
        cos_f = float(np.dot(c["emb"], female_centroid))
        if cos_m >= cos_f:
            all_male_sims.append(cos_m)
        else:
            all_female_sims.append(cos_f)

    try:
        male_thr, female_thr, thr_stats = compute_centroid_thresholds(inter_cos, all_male_sims, all_female_sims)
    except ValueError as exc:
        raise SystemExit(str(exc))

    centroid_stats = {
        "maleSeeds": len(male_seed),
        "femaleSeeds": len(female_seed),
        "valCleanCount": len(val_candidates),
        "valMaleNearest": len(all_male_sims),
        "valFemaleNearest": len(all_female_sims),
        "margin": args.centroid_margin,
        **thr_stats,
    }
    print("[centroid] Validation centroids:", json.dumps(centroid_stats), flush=True)

    val_selected: list[dict[str, Any]] = []
    val_counts: Counter[int] = Counter()
    for c in sorted(val_candidates, key=lambda x: x["digest"]):
        cos_m = float(np.dot(c["emb"], male_centroid))
        cos_f = float(np.dot(c["emb"], female_centroid))
        spk = classify_by_centroids(cos_m, cos_f, male_thr, female_thr, margin=args.centroid_margin)
        if spk is None or (args.max_val_per_speaker and val_counts[spk] >= args.max_val_per_speaker):
            c["wav_path"].unlink(missing_ok=True)
            rejections["val_centroid_or_cap"] += 1
            continue
        val_counts[spk] += 1
        c.pop("emb", None)
        c["speaker"] = spk
        c["is_studio"] = True
        val_selected.append(c)

    del val_candidates, male_seed, female_seed, male_refined, female_refined, male_embs, female_embs, male_c0, female_c0
    gc.collect()

    # Pass 2: Train shards (extract Studio RASA 422 & 423 + optional clean multi-speaker replay)
    train_studio: list[dict[str, Any]] = []
    replay_candidates: list[dict[str, Any]] = []
    studio_counts: Counter[int] = Counter()
    max_per_spk = args.max_per_speaker
    if args.max_studio_clips:
        max_per_spk = min(max_per_spk or args.max_studio_clips, max(1, (args.max_studio_clips + 1) // 2))
    max_replay_pool = args.max_replay_pool
    if max_per_spk:
        max_replay_pool = min(max_replay_pool, max(100, int(max_per_spk * 2 * max(args.replay_ratio, 0.0) * 2)))

    for shard_idx, shard_name in enumerate(train_shards, 1):
        both_full = bool(max_per_spk and studio_counts[422] >= max_per_spk and studio_counts[423] >= max_per_spk)
        if both_full and (args.replay_ratio <= 0 or len(replay_candidates) >= max_replay_pool):
            break
        shard_path = Path(
            hf_hub_download(
                args.dataset_id,
                repo_type="dataset",
                filename=shard_name,
                revision=revision,
                local_dir=str(tmp_shards),
            )
        )
        try:
            pq_file = pq.ParquetFile(shard_path)
            for batch in pq_file.iter_batches(batch_size=32, columns=["audio", "text"]):
                for row in batch.to_pylist():
                    text = normalize_bolbosh_text(row.get("text"))
                    if not is_valid_kashmiri_text(text):
                        rejections["train_invalid_text"] += 1
                        continue
                    try:
                        raw_audio, raw_sr = _decode_audio_bytes(row.get("audio"))
                        clean_audio, duration, contrast_db = process_waveform(
                            raw_audio,
                            raw_sr,
                            min_seconds=args.min_seconds,
                            max_seconds=args.max_seconds,
                            min_contrast_db=args.min_contrast_db,
                        )
                    except Exception as exc:
                        rejections[f"train_{exc if isinstance(exc, ValueError) else 'decode_error'}"] += 1
                        continue

                    audio_digest = hashlib.sha256(clean_audio.tobytes()).hexdigest()
                    dedup_key = f"train:{text}:{audio_digest[:16]}"
                    if dedup_key in seen_hashes:
                        rejections["train_duplicate"] += 1
                        continue
                    seen_hashes.add(dedup_key)

                    emb = _compute_wavlm_embedding(feat_extractor, wavlm_model, clean_audio, device)
                    cos_m = float(np.dot(emb, male_centroid))
                    cos_f = float(np.dot(emb, female_centroid))
                    spk = classify_by_centroids(cos_m, cos_f, male_thr, female_thr, margin=args.centroid_margin)

                    if spk is not None:
                        if max_per_spk and studio_counts[spk] >= max_per_spk:
                            rejections["studio_cap_reached"] += 1
                            continue
                        if args.max_studio_clips and len(train_studio) >= args.max_studio_clips:
                            rejections["studio_cap_reached"] += 1
                            continue
                        studio_counts[spk] += 1
                        stem = f"bolbosh_s_{spk:03d}_{clip_counter:05d}"
                        clip_counter += 1
                        wav_path = wav_dir / f"{stem}.wav"
                        sf.write(wav_path, np.clip(clean_audio, -1.0, 1.0), SAMPLE_RATE, subtype="PCM_16")
                        train_studio.append(
                            {
                                "stem": stem,
                                "wav_path": wav_path,
                                "speaker": spk,
                                "is_studio": True,
                                "text": text,
                                "duration": duration,
                                "contrast_db": contrast_db,
                                "digest": audio_digest,
                                "has_diacritics": bool(DIACRITIC_RE.search(text)),
                            }
                        )
                    elif args.replay_ratio > 0 and len(replay_candidates) < max_replay_pool and contrast_db >= 14.0:
                        pseudo_spk = int(audio_digest[:4], 16) % 422
                        stem = f"bolbosh_r_{pseudo_spk:03d}_{clip_counter:05d}"
                        clip_counter += 1
                        wav_path = replay_pool_dir / f"{stem}.wav"
                        sf.write(wav_path, np.clip(clean_audio, -1.0, 1.0), SAMPLE_RATE, subtype="PCM_16")
                        replay_candidates.append(
                            {
                                "stem": stem,
                                "wav_path": wav_path,
                                "speaker": pseudo_spk,
                                "is_studio": False,
                                "text": text,
                                "duration": duration,
                                "contrast_db": contrast_db,
                                "digest": audio_digest,
                                "has_diacritics": bool(DIACRITIC_RE.search(text)),
                            }
                        )
                    else:
                        rejections["non_rasa_rejected"] += 1
        finally:
            shard_path.unlink(missing_ok=True)
        print(
            f"[centroid] train shard {shard_idx}/{len(train_shards)}: male_422={studio_counts[422]} "
            f"female_423={studio_counts[423]} replay_pool={len(replay_candidates)}",
            flush=True,
        )

    shutil.rmtree(tmp_shards, ignore_errors=True)
    del wavlm_model, feat_extractor
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    if not train_studio:
        shutil.rmtree(replay_pool_dir, ignore_errors=True)
        raise SystemExit(f"No RASA studio utterances matched centroids. Rejections: {dict(rejections)}")

    replay_target = int(len(train_studio) * max(0.0, args.replay_ratio))
    replay_candidates.sort(key=lambda x: x["contrast_db"], reverse=True)
    selected_replay = replay_candidates[:replay_target]
    for item in selected_replay:
        dest = wav_dir / f"{item['stem']}.wav"
        shutil.move(str(item["wav_path"]), str(dest))
        item["wav_path"] = dest
    shutil.rmtree(replay_pool_dir, ignore_errors=True)

    splits: dict[str, list[str]] = {"train": [], "val": [], "test": []}
    studio_splits: dict[str, list[str]] = {"train": [], "val": []}
    bigvgan_splits: dict[str, list[str]] = {"train": [], "val": []}
    accepted_by_speaker: Counter[str] = Counter()
    durations: list[float] = []
    diacritic_count = 0

    for item in val_selected:
        line = f"{item['wav_path']}|{item['speaker']}|{item['text']}"
        splits["val"].append(line)
        studio_splits["val"].append(line)
        bigvgan_splits["val"].append(f"{item['stem']}|{item['text']}")
        accepted_by_speaker[str(item["speaker"])] += 1
        durations.append(item["duration"])
        if item["has_diacritics"]:
            diacritic_count += 1

    for item in train_studio + selected_replay:
        line = f"{item['wav_path']}|{item['speaker']}|{item['text']}"
        splits["train"].append(line)
        if item["is_studio"]:
            studio_splits["train"].append(line)
            bigvgan_splits["train"].append(f"{item['stem']}|{item['text']}")
        accepted_by_speaker[str(item["speaker"])] += 1
        durations.append(item["duration"])
        if item["has_diacritics"]:
            diacritic_count += 1

    total_accepted = len(val_selected) + len(train_studio) + len(selected_replay)
    report = {
        "dataset": args.dataset_id,
        "revision": revision,
        "speakerMode": "centroid",
        "license": "CC BY 4.0",
        "commercialUse": True,
        "sampleRate": SAMPLE_RATE,
        "hopSize": HOP_SIZE,
        "studioSpeakers": [422, 423],
        "centroidStats": centroid_stats,
        "replayRatioTarget": args.replay_ratio,
        "studioAccepted": len(train_studio) + len(val_selected),
        "replayAccepted": len(selected_replay),
        "totalAccepted": total_accepted,
        "hours": round(sum(durations) / 3600.0, 3),
        "diacriticCoverageRatio": round(diacritic_count / max(1, total_accepted), 4),
        "splits": {k: len(v) for k, v in splits.items()},
        "studioSplits": {k: len(v) for k, v in studio_splits.items()},
        "acceptedBySpeaker": dict(accepted_by_speaker.most_common(15)),
        "rejections": dict(rejections),
    }
    return _write_manifests_and_report(args, output, splits, studio_splits, bigvgan_splits, report)


def prepare_dataset(args: argparse.Namespace) -> dict[str, Any]:
    import shutil
    import numpy as np
    import soundfile as sf
    from datasets import Audio, load_dataset
    from huggingface_hub import HfApi

    if args.speaker_mode in ("auto", "centroid"):
        api = HfApi()
        for rev in (args.revision, "main"):
            try:
                all_files = api.list_repo_files(args.dataset_id, repo_type="dataset", revision=rev)
            except Exception as exc:
                print(f"[info] list_repo_files failed for rev={rev}: {type(exc).__name__}")
                continue
            has_parquet_splits = any(f.startswith("data/validation-") and f.endswith(".parquet") for f in all_files)
            use_centroid = args.speaker_mode == "centroid"
            if args.speaker_mode == "auto" and has_parquet_splits:
                try:
                    probe = load_dataset(args.dataset_id, split="validation", streaming=True, revision=rev)
                    _, _, speaker_col = _detect_columns(list(probe.column_names))
                    use_centroid = speaker_col is None
                except Exception:
                    use_centroid = True
            if use_centroid:
                return prepare_dataset_centroid(args, rev, all_files)
            break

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

    report = {
        "dataset": args.dataset_id,
        "revision": args.revision,
        "speakerMode": "column",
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
    return _write_manifests_and_report(args, output, splits, studio_splits, bigvgan_splits, report)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-id", default=DATASET_ID)
    parser.add_argument("--revision", default=DATASET_REVISION)
    parser.add_argument("--output", type=Path, default=Path("/content/bolbosh-pro-data"))
    parser.add_argument("--repo-dir", type=Path, default=None, help="Bolbosh repository root")
    parser.add_argument("--speaker-mode", choices=("auto", "centroid", "column"), default="auto")
    parser.add_argument("--studio-speakers", default="422,423")
    parser.add_argument("--replay-ratio", type=float, default=0.0)
    parser.add_argument("--max-per-speaker", type=int, default=4000)
    parser.add_argument("--max-val-per-speaker", type=int, default=300)
    parser.add_argument("--centroid-margin", type=float, default=0.08)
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
