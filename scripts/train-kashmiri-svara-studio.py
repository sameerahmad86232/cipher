#!/usr/bin/env python3
"""Curate studio-only Kashmiri speech and fine-tune Yemberzal-Svara TTS via FP16 LoRA.

Pipeline stages:
1. Text normalization (strictly preserving Kashmiri Perso-Arabic diacritics) and QA.
2. Audio QA: DC removal, clean polyphase 24 kHz resampling, silence trimming with
   60 ms margin + 5 ms fades, active-vs-floor SNR estimation, speech-rate checks.
3. Studio corpus curation across three distinct voices:
   - Kashmiri (KTTS Male): programindz/kashmiri-tts-single-speaker (48 kHz -> 24 kHz)
   - Kashmiri (Male) & Kashmiri (Female): studio RASA speakers extracted from
     GAASH-Lab/Bolbosh using F0 + WavLM speaker centroids built on 100%-RASA
     validation split, rejecting noisy/spontaneous IndicVoices-R speakers.
4. Single-GPU FP16/BF16 LoRA fine-tuning of sandysidhu12/yemberzal-tts-kashmiri
   with prompt-masked cross-entropy loss over SNAC 24 kHz audio tokens.
5. Side-by-side base vs fine-tuned evaluation across 6 Kashmiri test sentences
   and clean zip packaging for Kaggle output retrieval.
"""

from __future__ import annotations

import os

# Keep large HF model/dataset caches off /kaggle/working (19.5 GB limit) before importing HF libs.
os.environ["HF_HOME"] = "/tmp/hf_cache"
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import gc
import hashlib
import heapq
import io
import json
import math
import re
import shutil
import subprocess
import time
import unicodedata
import zipfile
from collections import Counter
from pathlib import Path

import librosa
import numpy as np
import pyarrow.parquet as pq
import soundfile as sf
import torch
import torch.nn.functional as F
from huggingface_hub import HfApi, hf_hub_download
from peft import LoraConfig, get_peft_model
from scipy.signal import resample_poly
from snac import SNAC
from torch.utils.data import Dataset
from transformers import (
    AutoModelForAudioXVector,
    AutoModelForCausalLM,
    AutoTokenizer,
    Trainer,
    TrainerCallback,
    TrainingArguments,
    Wav2Vec2FeatureExtractor,
)


# ---------------------------------------------------------------------------
# Constants & Configuration
# ---------------------------------------------------------------------------

BASE_MODEL_ID = os.getenv("BASE_MODEL_ID", "sandysidhu12/yemberzal-tts-kashmiri")
SNAC_MODEL_ID = "hubertsiuzdak/snac_24khz"
WAVLM_MODEL_ID = "microsoft/wavlm-base-plus-sv"

KTTS_DATASET_ID = "programindz/kashmiri-tts-single-speaker"
KTTS_REVISION = "6819f8b4a49d6c8070008ba69bf255b6b8296b09"
BOLBOSH_DATASET_ID = "GAASH-Lab/Bolbosh"

TARGET_SR = 24_000
WAVLM_SR = 16_000
MAX_SEQ_LEN = int(os.getenv("MAX_SEQ_LEN", "1280"))
MIN_DURATION = 1.2
MAX_DURATION = 11.5
MIN_KTTS_SNR = 18.0
MIN_RASA_SNR = 20.0
MIN_SPEAKER_COS = 0.75
MIN_SPEAKER_MARGIN = 0.12
MAX_PER_RASA_VOICE = int(os.getenv("MAX_PER_RASA_VOICE", "3000"))

TTS_EPOCHS = float(os.getenv("TTS_EPOCHS", "2"))
MAX_TRAIN_SECONDS = int(os.getenv("MAX_TRAIN_SECONDS", "22500"))  # 6h 15m wall-clock cap
AUTO_RESUME = os.getenv("AUTO_RESUME", "1") == "1"
SAVE_ONLY_MODEL = os.getenv("SAVE_ONLY_MODEL", "1") == "1"
EVAL_SAVE_STEPS = int(os.getenv("EVAL_SAVE_STEPS", "150"))
SEED = 42

VOICE_KTTS = "Kashmiri (KTTS Male)"
VOICE_RASA_MALE = "Kashmiri (Male)"
VOICE_RASA_FEMALE = "Kashmiri (Female)"

WORKING_DIR = Path(os.getenv("OUTPUT_ROOT", "/kaggle/working"))
CURATED_DIR = WORKING_DIR / "curated_snac"
CHECKPOINTS_DIR = WORKING_DIR / "trainer_checkpoints"
LORA_OUT_DIR = WORKING_DIR / "kashmiri-svara-studio-v1-lora"
SAMPLES_OUT_DIR = WORKING_DIR / "kashmiri-svara-studio-v1-samples"

# Verified Svara / Orpheus / Yemberzal special token IDs
BOS_TOKEN = 128000
EOT_TOKEN = 128009
AUDIO_TOKEN = 156939
START_OF_SPEECH = 128257
END_OF_SPEECH = 128258
START_OF_HUMAN = 128259
END_OF_HUMAN = 128260
START_OF_AI = 128261
END_OF_AI = 128262
PAD_TOKEN = 128263
AUDIO_OFFSETS = [128266 + i * 4096 for i in range(7)]


# ---------------------------------------------------------------------------
# Text Normalization (Parity with scripts/kashmiri_speech_frontend.py)
# ---------------------------------------------------------------------------

VARIANTS = str.maketrans({
    "ك": "ک", "ي": "ی", "ى": "ی", "ئ": "یٔ", "ة": "ہ", "ه": "ہ",
    "أ": "ا", "إ": "ا", "ٱ": "ا", "ٵ": "ٲ",
    "ۅ": "ۄ", "ٛ": "ْ",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
})
REMOVED_CONTROLS = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u061c", "\u200e", "\u200f"}
PUNCTUATION = {",": "،", ";": "؛", "?": "؟", ".": "۔"}
KASHMIRI_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f]")

BENCHMARK_SENTENCES = [
    ("01-greeting", "اَلسَلامُ عَلَیکُم، تُہۍ کِتھ پٲٹھۍ چھِو؟"),
    ("02-intro", "مےٚ ناو چھُ سمیر، بہٕ چھُس کویل پُلوامہٕ پؠٹھ۔"),
    ("03-diacritics", "کٲشُر زَبان چھِ اَکھ سؠٹھاہ خوٗبصوٗرَت تہٕ شیٖریٖن زَبان۔"),
    ("04-proverb", "عِلم چھُ سارِوٕے کھۄتہٕ بٔڑ دَولَتھ تہٕ اِنسانَس صٔحیٖح وَتھ ہاوان۔"),
    ("05-long", "اَسہِ گَژھِ کٲشُر زَبان صاف لِکھُن، پَرُن تہٕ پنٛنؠن گَرَن منٛز بولُن۔"),
    ("06-question", "تُہۍ کُس کِتاب پَران چھِو تہٕ کَر گَژھِو گَرٕ؟"),
]


def normalize_for_tts(text: str) -> str:
    """Normalize code points and typography while preserving Kashmiri diacritics."""
    if not isinstance(text, str):
        raise TypeError("Kashmiri speech normalization expects a string")
    value = unicodedata.normalize("NFKC", text)
    value = "".join(ch for ch in value if ch not in REMOVED_CONTROLS and unicodedata.category(ch) != "Cf")
    value = value.translate(VARIANTS)
    value = "".join(PUNCTUATION.get(ch, ch) for ch in value)
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"([،؛؟۔!])(?:\s*\1)+", r"\1", value)
    value = re.sub(r"\s*([،؛؟۔!])\s*", r"\1 ", value)
    return unicodedata.normalize("NFC", value).strip()


def is_valid_kashmiri_text(text: str) -> tuple[bool, str]:
    if not text or len(text) < 2 or len(text) > 300:
        return False, "text_length"
    if any(ch in text for ch in "<>{}") or "http://" in text.casefold() or "https://" in text.casefold():
        return False, "text_markup"
    arabic_chars = sum(1 for ch in text if "\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f")
    if arabic_chars < 2 or not KASHMIRI_RE.search(text):
        return False, "missing_kashmiri_text"
    return True, ""


def stable_bucket(text: str, raw: bytes) -> int:
    digest = hashlib.sha256(text.encode("utf-8") + raw[:4096]).hexdigest()
    return int(digest[:8], 16) % 100


# ---------------------------------------------------------------------------
# Audio Decoding, Resampling, Trimming & QA
# ---------------------------------------------------------------------------

def extract_audio_bytes(value: object) -> bytes | None:
    if isinstance(value, dict):
        value = value.get("bytes")
    if isinstance(value, memoryview):
        value = value.tobytes()
    return value if isinstance(value, bytes) and len(value) > 0 else None


def decode_audio_bytes(raw: bytes) -> tuple[np.ndarray, int]:
    """Decode WAV/FLAC via soundfile with ffmpeg fallback for Opus-in-WAV."""
    try:
        audio, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=False)
        return np.asarray(audio, dtype=np.float32), int(sr)
    except Exception:
        process = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(TARGET_SR), "-f", "f32le", "pipe:1"],
            input=raw,
            capture_output=True,
            check=True,
        )
        return np.frombuffer(process.stdout, dtype="<f4").copy(), TARGET_SR


def resample_to_24k(audio: np.ndarray, source_sr: int) -> np.ndarray:
    source_sr = int(source_sr)
    if source_sr == TARGET_SR:
        return np.asarray(audio, dtype=np.float32)
    if source_sr == 48_000:
        return resample_poly(audio, 1, 2).astype(np.float32)
    if source_sr == 22_050:
        return resample_poly(audio, 160, 147).astype(np.float32)
    if source_sr == 16_000:
        return resample_poly(audio, 3, 2).astype(np.float32)
    divisor = math.gcd(source_sr, TARGET_SR)
    return resample_poly(audio, TARGET_SR // divisor, source_sr // divisor).astype(np.float32)


def resample_24k_to_16k(audio_24k: np.ndarray) -> np.ndarray:
    return resample_poly(audio_24k, 2, 3).astype(np.float32)


def compute_snr_db(y: np.ndarray, sr: int = TARGET_SR) -> float:
    frame_len = max(1, int(0.025 * sr))
    n_frames = len(y) // frame_len
    if n_frames < 4:
        return 0.0
    frames = y[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1))
    sorted_rms = np.sort(frame_rms)
    k_top = max(1, int(math.ceil(0.30 * len(sorted_rms))))
    k_bot = max(1, int(math.ceil(0.10 * len(sorted_rms))))
    active_rms = float(np.mean(sorted_rms[-k_top:]))
    noise_rms = max(float(np.mean(sorted_rms[:k_bot])), 1e-6)
    return float(20.0 * math.log10(max(active_rms, 1e-8) / noise_rms))


def preprocess_audio(
    audio: np.ndarray,
    source_sr: int,
    normalized_text: str,
    min_snr_db: float,
) -> tuple[np.ndarray | None, dict]:
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    audio = np.asarray(audio, dtype=np.float32)
    if audio.size == 0 or not np.isfinite(audio).all():
        return None, {"reason": "non_finite_or_empty"}

    audio = audio - float(np.mean(audio))
    audio_24k = resample_to_24k(audio, source_sr)
    if audio_24k.size == 0 or not np.isfinite(audio_24k).all():
        return None, {"reason": "non_finite_after_resample"}

    pre_peak = float(np.max(np.abs(audio_24k), initial=0.0))
    pre_rms = float(np.sqrt(np.mean(np.square(audio_24k, dtype=np.float64))))
    clipped_fraction = float(np.mean(np.abs(audio_24k) >= 0.999))
    if pre_peak < 0.02 or pre_rms < 0.004:
        return None, {"reason": "silent_or_low_level"}
    if clipped_fraction > 0.001:
        return None, {"reason": "clipped"}

    _, (start_idx, end_idx) = librosa.effects.trim(audio_24k, top_db=35)
    margin = int(0.060 * TARGET_SR)
    start_idx = max(0, int(start_idx) - margin)
    end_idx = min(len(audio_24k), int(end_idx) + margin)
    trimmed = audio_24k[start_idx:end_idx].copy()
    if trimmed.size == 0:
        return None, {"reason": "empty_after_trim"}

    fade = int(0.005 * TARGET_SR)
    if len(trimmed) > 2 * fade:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        trimmed[:fade] *= ramp
        trimmed[-fade:] *= ramp[::-1]

    duration = len(trimmed) / TARGET_SR
    if duration < MIN_DURATION or duration > MAX_DURATION:
        return None, {"reason": "duration_out_of_range", "duration": round(duration, 3)}

    post_peak = float(np.max(np.abs(trimmed), initial=0.0))
    post_rms = float(np.sqrt(np.mean(np.square(trimmed, dtype=np.float64))))
    if post_peak < 0.02 or post_rms < 0.004:
        return None, {"reason": "silent_after_trim"}

    snr_db = compute_snr_db(trimmed, TARGET_SR)
    if snr_db < min_snr_db:
        return None, {"reason": "low_snr", "snr_db": round(snr_db, 2)}

    chars_per_sec = len(normalized_text) / duration
    if chars_per_sec < 4.0 or chars_per_sec > 28.0:
        return None, {"reason": "speech_rate_outlier", "cps": round(chars_per_sec, 2)}

    trimmed = (trimmed * (0.85 / post_peak)).astype(np.float32)
    return trimmed, {
        "duration": round(duration, 4),
        "snr_db": round(snr_db, 2),
        "chars_per_sec": round(chars_per_sec, 2),
    }


def extract_f0_median(y_24k: np.ndarray, sr: int = TARGET_SR) -> float | None:
    f0 = librosa.yin(y_24k, fmin=65, fmax=400, sr=sr, frame_length=2048, hop_length=512)
    frame_rms = librosa.feature.rms(y=y_24k, frame_length=2048, hop_length=512, center=True)[0]
    if len(f0) != len(frame_rms) or len(f0) == 0:
        return None
    med_rms = float(np.median(frame_rms))
    voiced = (frame_rms > 0.20 * med_rms) & (f0 > 68.0) & (f0 < 395.0)
    if int(np.sum(voiced)) < 5:
        return None
    return float(np.median(f0[voiced]))


# ---------------------------------------------------------------------------
# SNAC Packing / Unpacking & Svara Prompt Formatting
# ---------------------------------------------------------------------------

def pack_snac_codes(codes: list[torch.Tensor]) -> list[int]:
    c0 = codes[0][0].tolist()
    c1 = codes[1][0].tolist()
    c2 = codes[2][0].tolist()
    n_frames = min(len(c0), len(c1) // 2, len(c2) // 4)
    tokens: list[int] = []
    for i in range(n_frames):
        frame = (
            c0[i],
            c1[2 * i],
            c2[4 * i],
            c2[4 * i + 1],
            c1[2 * i + 1],
            c2[4 * i + 2],
            c2[4 * i + 3],
        )
        for j, code in enumerate(frame):
            tokens.append(int(code) + AUDIO_OFFSETS[j])
    return tokens


def encode_audio_snac(snac_model: SNAC, y_24k: np.ndarray, device: str) -> list[int]:
    wav = torch.from_numpy(y_24k).to(device=device, dtype=torch.float32).unsqueeze(0).unsqueeze(0)
    with torch.inference_mode():
        codes = snac_model.encode(wav)
    return pack_snac_codes(codes)


def unpack_snac_tokens(token_ids: list[int]) -> tuple[list[int], bool]:
    raw_codes: list[int] = []
    hit_eos = False
    for tok in token_ids:
        tok_i = int(tok)
        if tok_i == END_OF_SPEECH:
            hit_eos = True
            break
        if tok_i in (END_OF_AI, EOT_TOKEN):
            break
        band = len(raw_codes) % 7
        code = tok_i - AUDIO_OFFSETS[band]
        if 0 <= code < 4096:
            raw_codes.append(code)
    n_frames = len(raw_codes) // 7
    return raw_codes[: n_frames * 7], hit_eos


def decode_snac_tokens(snac_model: SNAC, token_ids: list[int], device: str) -> tuple[np.ndarray, int, bool]:
    raw_codes, hit_eos = unpack_snac_tokens(token_ids)
    n_frames = len(raw_codes) // 7
    if n_frames < 4:
        return np.zeros(0, dtype=np.float32), 0, hit_eos
    frames = torch.tensor(raw_codes, dtype=torch.long, device=device).view(n_frames, 7)
    streams = [
        frames[:, 0].view(1, -1),
        frames[:, [1, 4]].reshape(1, -1),
        frames[:, [2, 3, 5, 6]].reshape(1, -1),
    ]
    with torch.inference_mode():
        wav = snac_model.decode(streams).squeeze().float().cpu().numpy()
    return np.asarray(wav, dtype=np.float32), n_frames, hit_eos


def build_prompt_ids(tokenizer, voice_tag: str, normalized_text: str) -> list[int]:
    text_ids = tokenizer(f"{voice_tag}: {normalized_text}", add_special_tokens=False).input_ids
    return [
        BOS_TOKEN,
        START_OF_HUMAN,
        AUDIO_TOKEN,
        *text_ids,
        END_OF_HUMAN,
        EOT_TOKEN,
        START_OF_AI,
        START_OF_SPEECH,
    ]


def build_training_example(
    tokenizer,
    voice_tag: str,
    normalized_text: str,
    snac_tokens: list[int],
    max_seq_len: int = MAX_SEQ_LEN,
) -> dict | None:
    if len(snac_tokens) < 12 * 7:
        return None
    prompt_ids = build_prompt_ids(tokenizer, voice_tag, normalized_text)
    target_ids = [*snac_tokens, END_OF_SPEECH, END_OF_AI, EOT_TOKEN]
    input_ids = prompt_ids + target_ids
    if len(input_ids) > max_seq_len:
        return None
    labels = ([-100] * len(prompt_ids)) + target_ids
    return {"input_ids": input_ids, "labels": labels}


# ---------------------------------------------------------------------------
# Dataset & Collator
# ---------------------------------------------------------------------------

class CuratedSvaraDataset(Dataset):
    def __init__(self, records: list[dict]):
        self.records = records

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, idx: int) -> dict:
        row = self.records[idx]
        return {"input_ids": row["input_ids"], "labels": row["labels"]}


class SvaraDataCollator:
    def __init__(self, pad_token_id: int = PAD_TOKEN):
        self.pad_token_id = pad_token_id

    def __call__(self, features: list[dict]) -> dict[str, torch.Tensor]:
        max_len = max(len(item["input_ids"]) for item in features)
        input_ids = []
        attention_mask = []
        labels = []
        for item in features:
            pad_len = max_len - len(item["input_ids"])
            input_ids.append(item["input_ids"] + [self.pad_token_id] * pad_len)
            attention_mask.append([1] * len(item["input_ids"]) + [0] * pad_len)
            labels.append(item["labels"] + [-100] * pad_len)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }


class TimeLimitCallback(TrainerCallback):
    def __init__(self, max_seconds: int):
        self.start_time = time.monotonic()
        self.max_seconds = max_seconds
        self.stopped_early = False

    def on_step_end(self, args, state, control, **kwargs):
        if time.monotonic() - self.start_time >= self.max_seconds:
            self.stopped_early = True
            control.should_training_stop = True
            print(f"[TimeLimitCallback] Reached {self.max_seconds}s cap at step {state.global_step}; stopping cleanly.")


# ---------------------------------------------------------------------------
# Hugging Face Shard Streaming Helpers & WavLM Speaker Embeddings
# ---------------------------------------------------------------------------

def download_shard_tmp(repo_id: str, filename: str, tmp_dir: Path, revision: str | None = None) -> Path:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path_str = hf_hub_download(
        repo_id=repo_id,
        filename=filename,
        repo_type="dataset",
        revision=revision,
        local_dir=str(tmp_dir),
    )
    return Path(path_str)


def cleanup_shard(shard_path: Path, tmp_dir: Path) -> None:
    try:
        resolved = shard_path.resolve()
        if shard_path.exists() or shard_path.is_symlink():
            shard_path.unlink(missing_ok=True)
        if resolved != shard_path and resolved.exists():
            resolved.unlink(missing_ok=True)
    except Exception:
        pass
    cache_dir = tmp_dir / ".cache"
    if cache_dir.exists():
        shutil.rmtree(cache_dir, ignore_errors=True)


def compute_wavlm_embedding(feat_extractor, wavlm_model, y_24k: np.ndarray, device: str) -> np.ndarray:
    y_16k = resample_24k_to_16k(y_24k)
    inputs = feat_extractor(y_16k, sampling_rate=WAVLM_SR, padding=False, return_tensors="pt")
    inputs = {k: v.to(device) for k, v in inputs.items()}
    with torch.inference_mode():
        emb = wavlm_model(**inputs).embeddings
    emb = F.normalize(emb, p=2, dim=-1).squeeze(0).float().cpu().numpy()
    return emb


# ---------------------------------------------------------------------------
# Phase 1: Studio Data Curation
# ---------------------------------------------------------------------------

def curate_all_studio_data(tokenizer, snac_model: SNAC, feat_extractor, wavlm_model, device: str) -> dict:
    CURATED_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLES_OUT_DIR.mkdir(parents=True, exist_ok=True)

    api = HfApi()
    rejections: Counter = Counter()

    # ---------------- Part A: KTTS (48 kHz Single-Speaker Studio) ----------------
    print("[Curation A] Streaming KTTS corpus...", flush=True)
    ktts_tmp = Path("/tmp/ktts_shards")
    ktts_files = sorted(
        f for f in api.list_repo_files(KTTS_DATASET_ID, repo_type="dataset", revision=KTTS_REVISION)
        if f.startswith("data/") and f.endswith(".parquet")
    )
    if not ktts_files:
        raise RuntimeError("No KTTS parquet shards found")

    ktts_train: list[dict] = []
    ktts_val: list[dict] = []
    ktts_test_refs: list[dict] = []
    ktts_scanned = 0

    for shard_name in ktts_files:
        shard_path = download_shard_tmp(KTTS_DATASET_ID, shard_name, ktts_tmp, revision=KTTS_REVISION)
        try:
            pq_file = pq.ParquetFile(shard_path)
            for batch in pq_file.iter_batches(batch_size=32, columns=["audio", "text"]):
                for row in batch.to_pylist():
                    ktts_scanned += 1
                    raw = extract_audio_bytes(row.get("audio"))
                    if not raw:
                        rejections["ktts:missing_audio"] += 1
                        continue
                    norm_text = normalize_for_tts(str(row.get("text") or ""))
                    ok_text, text_reason = is_valid_kashmiri_text(norm_text)
                    if not ok_text:
                        rejections[f"ktts:{text_reason}"] += 1
                        continue
                    try:
                        raw_wav, raw_sr = decode_audio_bytes(raw)
                    except Exception:
                        rejections["ktts:decode_error"] += 1
                        continue
                    y_24k, meta = preprocess_audio(raw_wav, raw_sr, norm_text, MIN_KTTS_SNR)
                    if y_24k is None:
                        rejections[f"ktts:{meta['reason']}"] += 1
                        continue

                    bucket = stable_bucket(norm_text, raw)
                    if bucket < 2:
                        if len(ktts_test_refs) < 50:
                            if len(ktts_test_refs) < 3:
                                ref_path = SAMPLES_OUT_DIR / f"ref_ktts_{len(ktts_test_refs) + 1:02d}.wav"
                                sf.write(ref_path, y_24k, TARGET_SR, subtype="PCM_16")
                                ktts_test_refs.append({
                                    "file": ref_path.name,
                                    "voice": VOICE_KTTS,
                                    "text": norm_text,
                                    **meta,
                                })
                            else:
                                ktts_test_refs.append({"voice": VOICE_KTTS, "text": norm_text, **meta})
                        continue

                    snac_tokens = encode_audio_snac(snac_model, y_24k, device)
                    ex = build_training_example(tokenizer, VOICE_KTTS, norm_text, snac_tokens)
                    if ex is None:
                        rejections["ktts:seq_too_long_or_short"] += 1
                        continue
                    rec = {
                        **ex,
                        "voice": VOICE_KTTS,
                        "source": "ktts",
                        "duration": meta["duration"],
                        "snr_db": meta["snr_db"],
                        "text": norm_text,
                    }
                    if bucket < 6 and len(ktts_val) < 100:
                        ktts_val.append(rec)
                    else:
                        ktts_train.append(rec)
        finally:
            cleanup_shard(shard_path, ktts_tmp)
    shutil.rmtree(ktts_tmp, ignore_errors=True)
    print(
        f"[Curation A] KTTS done: scanned={ktts_scanned} train={len(ktts_train)} val={len(ktts_val)} test_heldout={len(ktts_test_refs)}",
        flush=True,
    )

    # ---------------- Part B1: Bolbosh Validation (100% Studio RASA) ----------------
    print("[Curation B1] Building RASA Male/Female centroids from Bolbosh validation split...", flush=True)
    bolbosh_tmp = Path("/tmp/bolbosh_shards")
    bolbosh_all_files = api.list_repo_files(BOLBOSH_DATASET_ID, repo_type="dataset")
    val_shards = sorted(f for f in bolbosh_all_files if f.startswith("data/validation-") and f.endswith(".parquet"))
    train_shards = sorted(f for f in bolbosh_all_files if f.startswith("data/train-") and f.endswith(".parquet"))
    test_shards = sorted(f for f in bolbosh_all_files if f.startswith("data/test-") and f.endswith(".parquet"))
    if not val_shards or not train_shards:
        raise RuntimeError("Missing Bolbosh parquet shards")

    val_candidates: list[dict] = []
    val_scanned = 0
    for shard_name in val_shards:
        shard_path = download_shard_tmp(BOLBOSH_DATASET_ID, shard_name, bolbosh_tmp)
        try:
            pq_file = pq.ParquetFile(shard_path)
            for batch in pq_file.iter_batches(batch_size=32, columns=["audio", "text"]):
                for row in batch.to_pylist():
                    val_scanned += 1
                    raw = extract_audio_bytes(row.get("audio"))
                    if not raw:
                        rejections["bolbosh_val:missing_audio"] += 1
                        continue
                    norm_text = normalize_for_tts(str(row.get("text") or ""))
                    ok_text, text_reason = is_valid_kashmiri_text(norm_text)
                    if not ok_text:
                        rejections[f"bolbosh_val:{text_reason}"] += 1
                        continue
                    try:
                        raw_wav, raw_sr = decode_audio_bytes(raw)
                    except Exception:
                        rejections["bolbosh_val:decode_error"] += 1
                        continue
                    y_24k, meta = preprocess_audio(raw_wav, raw_sr, norm_text, MIN_RASA_SNR)
                    if y_24k is None:
                        rejections[f"bolbosh_val:{meta['reason']}"] += 1
                        continue
                    f0_med = extract_f0_median(y_24k, TARGET_SR)
                    emb = compute_wavlm_embedding(feat_extractor, wavlm_model, y_24k, device)
                    snac_tokens = encode_audio_snac(snac_model, y_24k, device)
                    val_candidates.append({
                        "text": norm_text,
                        "f0": f0_med,
                        "emb": emb,
                        "snac_tokens": snac_tokens,
                        "hash": hashlib.sha256(norm_text.encode("utf-8") + raw[:1024]).hexdigest(),
                        **meta,
                    })
        finally:
            cleanup_shard(shard_path, bolbosh_tmp)

    male_seed = sorted(
        [c for c in val_candidates if c["f0"] is not None and c["f0"] < 155.0],
        key=lambda x: x["snr_db"],
        reverse=True,
    )[:150]
    female_seed = sorted(
        [c for c in val_candidates if c["f0"] is not None and c["f0"] > 175.0],
        key=lambda x: x["snr_db"],
        reverse=True,
    )[:150]
    if len(male_seed) < 40 or len(female_seed) < 40:
        raise RuntimeError(f"Insufficient F0-separated RASA seeds: male={len(male_seed)}, female={len(female_seed)}")

    male_embs = np.stack([c["emb"] for c in male_seed], axis=0)
    female_embs = np.stack([c["emb"] for c in female_seed], axis=0)
    male_centroid = male_embs.mean(axis=0)
    male_centroid = male_centroid / np.linalg.norm(male_centroid)
    female_centroid = female_embs.mean(axis=0)
    female_centroid = female_centroid / np.linalg.norm(female_centroid)

    inter_cos = float(np.dot(male_centroid, female_centroid))
    male_sims = male_embs @ male_centroid
    female_sims = female_embs @ female_centroid
    male_intra_cos = float(np.mean(male_sims))
    female_intra_cos = float(np.mean(female_sims))
    male_thr = max(0.65, min(0.75, float(np.percentile(male_sims, 10)) - 0.03))
    female_thr = max(0.65, min(0.75, float(np.percentile(female_sims, 10)) - 0.03))
    print(
        f"[Curation B1] Centroids ready: val_scanned={val_scanned} val_clean={len(val_candidates)} "
        f"inter_cos={inter_cos:.3f} male_intra={male_intra_cos:.3f} female_intra={female_intra_cos:.3f} "
        f"male_thr={male_thr:.3f} female_thr={female_thr:.3f} margin={MIN_SPEAKER_MARGIN:.2f}",
        flush=True,
    )
    if inter_cos >= 0.70:
        raise RuntimeError(f"RASA Male/Female centroids too close: inter_cos={inter_cos:.3f}")

    rasa_val_male: list[dict] = []
    rasa_val_female: list[dict] = []
    for c in sorted(val_candidates, key=lambda x: x["hash"]):
        cos_m = float(np.dot(c["emb"], male_centroid))
        cos_f = float(np.dot(c["emb"], female_centroid))
        if cos_m >= male_thr and (cos_m - cos_f) >= MIN_SPEAKER_MARGIN and len(rasa_val_male) < 100:
            ex = build_training_example(tokenizer, VOICE_RASA_MALE, c["text"], c["snac_tokens"])
            if ex is not None:
                rasa_val_male.append({
                    **ex,
                    "voice": VOICE_RASA_MALE,
                    "source": "bolbosh_rasa_val",
                    "duration": c["duration"],
                    "snr_db": c["snr_db"],
                    "text": c["text"],
                })
        elif cos_f >= female_thr and (cos_f - cos_m) >= MIN_SPEAKER_MARGIN and len(rasa_val_female) < 100:
            ex = build_training_example(tokenizer, VOICE_RASA_FEMALE, c["text"], c["snac_tokens"])
            if ex is not None:
                rasa_val_female.append({
                    **ex,
                    "voice": VOICE_RASA_FEMALE,
                    "source": "bolbosh_rasa_val",
                    "duration": c["duration"],
                    "snr_db": c["snr_db"],
                    "text": c["text"],
                })
        if len(rasa_val_male) >= 100 and len(rasa_val_female) >= 100:
            break
    del val_candidates, male_seed, female_seed, male_embs, female_embs
    gc.collect()

    # ---------------- Part B2: Bolbosh Train (Filter RASA Only) ----------------
    print(f"[Curation B2] Streaming {len(train_shards)} Bolbosh train shards (RASA speaker-filtered)...", flush=True)
    rasa_heaps: dict[str, list[tuple[float, int, dict]]] = {VOICE_RASA_MALE: [], VOICE_RASA_FEMALE: []}
    train_scanned = 0
    seq_uid = 0

    for shard_idx, shard_name in enumerate(train_shards, 1):
        shard_path = download_shard_tmp(BOLBOSH_DATASET_ID, shard_name, bolbosh_tmp)
        try:
            pq_file = pq.ParquetFile(shard_path)
            for batch in pq_file.iter_batches(batch_size=32, columns=["audio", "text"]):
                for row in batch.to_pylist():
                    train_scanned += 1
                    raw = extract_audio_bytes(row.get("audio"))
                    if not raw:
                        rejections["bolbosh_train:missing_audio"] += 1
                        continue
                    norm_text = normalize_for_tts(str(row.get("text") or ""))
                    ok_text, text_reason = is_valid_kashmiri_text(norm_text)
                    if not ok_text:
                        rejections[f"bolbosh_train:{text_reason}"] += 1
                        continue
                    try:
                        raw_wav, raw_sr = decode_audio_bytes(raw)
                    except Exception:
                        rejections["bolbosh_train:decode_error"] += 1
                        continue
                    y_24k, meta = preprocess_audio(raw_wav, raw_sr, norm_text, MIN_RASA_SNR)
                    if y_24k is None:
                        rejections[f"bolbosh_train:{meta['reason']}"] += 1
                        continue

                    emb = compute_wavlm_embedding(feat_extractor, wavlm_model, y_24k, device)
                    cos_m = float(np.dot(emb, male_centroid))
                    cos_f = float(np.dot(emb, female_centroid))
                    if cos_m >= male_thr and (cos_m - cos_f) >= MIN_SPEAKER_MARGIN:
                        voice = VOICE_RASA_MALE
                        cos_self = cos_m
                    elif cos_f >= female_thr and (cos_f - cos_m) >= MIN_SPEAKER_MARGIN:
                        voice = VOICE_RASA_FEMALE
                        cos_self = cos_f
                    else:
                        rejections["bolbosh_train:speaker_rejected"] += 1
                        continue

                    heap = rasa_heaps[voice]
                    snr_val = float(meta["snr_db"])
                    if len(heap) >= MAX_PER_RASA_VOICE and snr_val <= heap[0][0]:
                        rejections["bolbosh_train:cap_replaced_lower_snr"] += 1
                        continue

                    snac_tokens = encode_audio_snac(snac_model, y_24k, device)
                    ex = build_training_example(tokenizer, voice, norm_text, snac_tokens)
                    if ex is None:
                        rejections["bolbosh_train:seq_too_long_or_short"] += 1
                        continue
                    seq_uid += 1
                    rec = {
                        **ex,
                        "voice": voice,
                        "source": "bolbosh_rasa_train",
                        "duration": meta["duration"],
                        "snr_db": meta["snr_db"],
                        "speaker_cos": round(cos_self, 4),
                        "text": norm_text,
                    }
                    if len(heap) < MAX_PER_RASA_VOICE:
                        heapq.heappush(heap, (snr_val, seq_uid, rec))
                    else:
                        heapq.heapreplace(heap, (snr_val, seq_uid, rec))
        finally:
            cleanup_shard(shard_path, bolbosh_tmp)
        print(
            f"  shard {shard_idx}/{len(train_shards)} scanned={train_scanned} "
            f"male={len(rasa_heaps[VOICE_RASA_MALE])} female={len(rasa_heaps[VOICE_RASA_FEMALE])}",
            flush=True,
        )

    # ---------------- Part B3: Bolbosh Held-Out Test Reference WAVs ----------------
    rasa_test_refs: list[dict] = []
    if test_shards:
        shard_path = download_shard_tmp(BOLBOSH_DATASET_ID, test_shards[0], bolbosh_tmp)
        try:
            pq_file = pq.ParquetFile(shard_path)
            for batch in pq_file.iter_batches(batch_size=16, columns=["audio", "text"]):
                for row in batch.to_pylist():
                    if len(rasa_test_refs) >= 3:
                        break
                    raw = extract_audio_bytes(row.get("audio"))
                    norm_text = normalize_for_tts(str(row.get("text") or ""))
                    ok_text, _ = is_valid_kashmiri_text(norm_text)
                    if not raw or not ok_text:
                        continue
                    try:
                        raw_wav, raw_sr = decode_audio_bytes(raw)
                    except Exception:
                        continue
                    y_24k, meta = preprocess_audio(raw_wav, raw_sr, norm_text, MIN_RASA_SNR)
                    if y_24k is None:
                        continue
                    emb = compute_wavlm_embedding(feat_extractor, wavlm_model, y_24k, device)
                    cos_m = float(np.dot(emb, male_centroid))
                    cos_f = float(np.dot(emb, female_centroid))
                    voice = VOICE_RASA_MALE if cos_m >= cos_f else VOICE_RASA_FEMALE
                    ref_path = SAMPLES_OUT_DIR / f"ref_rasa_{len(rasa_test_refs) + 1:02d}.wav"
                    sf.write(ref_path, y_24k, TARGET_SR, subtype="PCM_16")
                    rasa_test_refs.append({"file": ref_path.name, "voice": voice, "text": norm_text, **meta})
                if len(rasa_test_refs) >= 3:
                    break
        finally:
            cleanup_shard(shard_path, bolbosh_tmp)
    shutil.rmtree(bolbosh_tmp, ignore_errors=True)

    rasa_train_male = [item[2] for item in rasa_heaps[VOICE_RASA_MALE]]
    rasa_train_female = [item[2] for item in rasa_heaps[VOICE_RASA_FEMALE]]
    train_records = ktts_train + rasa_train_male + rasa_train_female
    val_records = ktts_val + rasa_val_male + rasa_val_female

    rng = np.random.default_rng(SEED)
    perm = rng.permutation(len(train_records))
    train_records = [train_records[int(i)] for i in perm]

    with (CURATED_DIR / "train.jsonl").open("w", encoding="utf-8") as f:
        for r in train_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with (CURATED_DIR / "val.jsonl").open("w", encoding="utf-8") as f:
        for r in val_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def summarize_voice(rows: list[dict]) -> dict:
        if not rows:
            return {"count": 0, "hours": 0.0, "meanSnrDb": 0.0}
        return {
            "count": len(rows),
            "hours": round(sum(r["duration"] for r in rows) / 3600.0, 3),
            "meanSnrDb": round(float(np.mean([r["snr_db"] for r in rows])), 2),
        }

    voice_summary = {
        VOICE_KTTS: summarize_voice(ktts_train),
        VOICE_RASA_MALE: summarize_voice(rasa_train_male),
        VOICE_RASA_FEMALE: summarize_voice(rasa_train_female),
    }
    report = {
        "totalTrainSamples": len(train_records),
        "totalValSamples": len(val_records),
        "totalTrainHours": round(sum(r["duration"] for r in train_records) / 3600.0, 3),
        "voicesTrain": voice_summary,
        "voicesVal": {
            VOICE_KTTS: len(ktts_val),
            VOICE_RASA_MALE: len(rasa_val_male),
            VOICE_RASA_FEMALE: len(rasa_val_female),
        },
        "centroidStats": {
            "interCentroidCosine": round(inter_cos, 4),
            "maleIntraCosine": round(male_intra_cos, 4),
            "femaleIntraCosine": round(female_intra_cos, 4),
            "maleCosThreshold": round(male_thr, 4),
            "femaleCosThreshold": round(female_thr, 4),
            "speakerMargin": MIN_SPEAKER_MARGIN,
        },
        "heldoutTestReferences": ktts_test_refs[:3] + rasa_test_refs,
        "rejections": dict(rejections),
    }
    (CURATED_DIR / "curation-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[Curation Summary]", json.dumps(report["voicesTrain"], ensure_ascii=False, indent=2), flush=True)

    if len(train_records) < 4000:
        raise RuntimeError(f"Insufficient curated training samples: {len(train_records)} < 4000")
    for v_name, stats in voice_summary.items():
        if stats["count"] < 1000:
            raise RuntimeError(f"Voice {v_name} has too few clean samples: {stats['count']} < 1000")

    return {"train": train_records, "val": val_records, "report": report}


# ---------------------------------------------------------------------------
# Phase 2 & 3: FP16 LoRA Training + Evaluation + Packaging
# ---------------------------------------------------------------------------

def assert_cuda_single_gpu() -> tuple[bool, torch.dtype]:
    if not torch.cuda.is_available():
        raise SystemExit("CUDA GPU is required; no training was started.")
    if torch.cuda.device_count() != 1:
        raise SystemExit("Must run on one visible GPU; set CUDA_VISIBLE_DEVICES=0 before launching Python.")
    cap = torch.cuda.get_device_capability(0)
    use_bf16 = cap[0] >= 8 and torch.cuda.is_bf16_supported()
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16
    props = torch.cuda.get_device_properties(0)
    print(
        f"[Hardware] GPU={props.name} VRAM={props.total_memory / 1024**3:.1f} GiB "
        f"CC={cap[0]}.{cap[1]} dtype={compute_dtype}",
        flush=True,
    )
    return use_bf16, compute_dtype


def write_inference_and_license_files() -> None:
    infer_code = '''#!/usr/bin/env python3
"""Standalone inference script for Kashmiri Svara Studio LoRA TTS."""

import argparse
import torch
import soundfile as sf
from peft import PeftModel
from snac import SNAC
from transformers import AutoModelForCausalLM, AutoTokenizer

BOS_TOKEN = 128000
EOT_TOKEN = 128009
AUDIO_TOKEN = 156939
START_OF_SPEECH = 128257
END_OF_SPEECH = 128258
START_OF_HUMAN = 128259
END_OF_HUMAN = 128260
START_OF_AI = 128261
PAD_TOKEN = 128263
AUDIO_OFFSETS = [128266 + i * 4096 for i in range(7)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--adapter-dir", default=".")
    p.add_argument("--base-model", default="sandysidhu12/yemberzal-tts-kashmiri")
    p.add_argument("--voice", default="Kashmiri (KTTS Male)",
                   choices=["Kashmiri (KTTS Male)", "Kashmiri (Male)", "Kashmiri (Female)"])
    p.add_argument("--text", required=True)
    p.add_argument("--out", default="output.wav")
    args = p.parse_args()

    import unicodedata
    tok = AutoTokenizer.from_pretrained(args.adapter_dir)
    base = AutoModelForCausalLM.from_pretrained(args.base_model, torch_dtype=torch.float16, device_map="auto")
    model = PeftModel.from_pretrained(base, args.adapter_dir).to(torch.float16).eval()
    codec = SNAC.from_pretrained("hubertsiuzdak/snac_24khz").eval().cpu()

    text = unicodedata.normalize("NFC", args.text.strip())
    words = tok(f"{args.voice}: {text}", add_special_tokens=False).input_ids
    prompt = [BOS_TOKEN, START_OF_HUMAN, AUDIO_TOKEN, *words, END_OF_HUMAN, EOT_TOKEN, START_OF_AI, START_OF_SPEECH]
    inp = torch.tensor([prompt], dtype=torch.long, device=next(model.parameters()).device)
    with torch.inference_mode():
        gen = model.generate(
            inp, max_new_tokens=1400, do_sample=True, temperature=0.55, top_p=0.92,
            repetition_penalty=1.12, eos_token_id=END_OF_SPEECH, pad_token_id=PAD_TOKEN
        )
    raw = []
    for t in gen[0, inp.shape[1]:].tolist():
        if t == END_OF_SPEECH:
            break
        c = int(t) - AUDIO_OFFSETS[len(raw) % 7]
        if 0 <= c < 4096:
            raw.append(c)
    n = len(raw) // 7
    frames = torch.tensor(raw[: n * 7], dtype=torch.long).view(n, 7)
    streams = [frames[:, 0].view(1, -1), frames[:, [1, 4]].reshape(1, -1), frames[:, [2, 3, 5, 6]].reshape(1, -1)]
    with torch.inference_mode():
        wav = codec.decode(streams).squeeze().float().cpu().numpy()
    sf.write(args.out, wav, 24000, subtype="PCM_16")
    print(f"Saved {args.out} ({len(wav)/24000:.2f}s)")


if __name__ == "__main__":
    main()
'''
    (LORA_OUT_DIR / "infer.py").write_text(infer_code, encoding="utf-8")

    license_txt = (
        "Kashmiri Svara Studio TTS v1 — Model & Data Attribution\n"
        "======================================================\n\n"
        "1. Base Model: sandysidhu12/yemberzal-tts-kashmiri (Llama-3.2-3B + SNAC 24 kHz),\n"
        "   derived from kenpath/svara-tts-v1 (Apache-2.0) and Orpheus / Meta Llama 3.2\n"
        "   (Meta Llama 3 Community License).\n"
        "2. Audio Codec: hubertsiuzdak/snac_24khz (MIT License).\n"
        "3. Training Data Sources:\n"
        "   - KTTS Single-Speaker Corpus (programindz/kashmiri-tts-single-speaker, DOI: 10.17632/5c4dcvxdmb.2):\n"
        "     CC BY-NC 3.0 — NON-COMMERCIAL USE ONLY WITH ATTRIBUTION.\n"
        "   - Bolbosh Studio RASA Subset (GAASH-Lab/Bolbosh, arXiv:2603.07513):\n"
        "     CC BY 4.0 with upstream RASA / AI4Bharat attribution.\n"
        "4. Release Status: Experimental AI-generated speech synthesis model; human\n"
        "   native-speaker listening review is required before production use.\n"
    )
    LORA_OUT_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLES_OUT_DIR.mkdir(parents=True, exist_ok=True)
    (LORA_OUT_DIR / "LICENSE-DATA.txt").write_text(license_txt, encoding="utf-8")
    (SAMPLES_OUT_DIR / "LICENSE-DATA.txt").write_text(license_txt, encoding="utf-8")


def load_curated_from_disk(curated_dir: Path = CURATED_DIR) -> dict | None:
    train_path = curated_dir / "train.jsonl"
    val_path = curated_dir / "val.jsonl"
    report_path = curated_dir / "curation-report.json"
    if not (train_path.is_file() and val_path.is_file() and report_path.is_file()):
        return None
    if train_path.stat().st_size == 0 or val_path.stat().st_size == 0 or report_path.stat().st_size == 0:
        return None
    train_records = [json.loads(line) for line in train_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    val_records = [json.loads(line) for line in val_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not train_records or not val_records:
        return None
    return {"train": train_records, "val": val_records, "report": report}


def find_latest_checkpoint(checkpoints_dir: Path = CHECKPOINTS_DIR) -> Path | None:
    if not checkpoints_dir.is_dir():
        return None
    candidates = []
    for path in checkpoints_dir.iterdir():
        if not path.is_dir() or not path.name.startswith("checkpoint-"):
            continue
        suffix = path.name.split("-")[-1]
        if suffix.isdigit() and (path / "trainer_state.json").is_file():
            candidates.append((int(suffix), path))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def run_side_by_side_eval(model, tokenizer) -> dict:
    print("[Eval] Running side-by-side base vs studio-finetuned synthesis...", flush=True)
    SAMPLES_OUT_DIR.mkdir(parents=True, exist_ok=True)
    model.gradient_checkpointing_disable()
    model.config.use_cache = True
    model.eval()
    device = next(model.parameters()).device

    snac_cpu = SNAC.from_pretrained(SNAC_MODEL_ID).eval().to("cpu")
    eval_rows: list[dict] = []

    configs = [
        ("base", VOICE_RASA_MALE, True),
        ("base", VOICE_RASA_FEMALE, True),
        ("finetuned", VOICE_RASA_MALE, False),
        ("finetuned", VOICE_RASA_FEMALE, False),
        ("finetuned", VOICE_KTTS, False),
    ]

    for tag, voice, disable_lora in configs:
        sub_dir = SAMPLES_OUT_DIR / f"{tag}_{voice.lower().replace(' ', '_').replace('(', '').replace(')', '')}"
        sub_dir.mkdir(parents=True, exist_ok=True)
        for sent_id, raw_text in BENCHMARK_SENTENCES:
            norm_text = normalize_for_tts(raw_text)
            prompt = build_prompt_ids(tokenizer, voice, norm_text)
            inp = torch.tensor([prompt], dtype=torch.long, device=device)

            torch.manual_seed(SEED)
            if torch.cuda.is_available():
                torch.cuda.manual_seed_all(SEED)

            try:
                if disable_lora:
                    with model.disable_adapter(), torch.inference_mode():
                        gen = model.generate(
                            inp,
                            max_new_tokens=1400,
                            do_sample=True,
                            temperature=0.55,
                            top_p=0.92,
                            repetition_penalty=1.12,
                            eos_token_id=END_OF_SPEECH,
                            pad_token_id=PAD_TOKEN,
                        )
                else:
                    with torch.inference_mode():
                        gen = model.generate(
                            inp,
                            max_new_tokens=1400,
                            do_sample=True,
                            temperature=0.55,
                            top_p=0.92,
                            repetition_penalty=1.12,
                            eos_token_id=END_OF_SPEECH,
                            pad_token_id=PAD_TOKEN,
                        )
                out_ids = gen[0, inp.shape[1]:].tolist()
                wav, n_frames, hit_eos = decode_snac_tokens(snac_cpu, out_ids, "cpu")
                if len(wav) < int(0.3 * TARGET_SR):
                    raise RuntimeError(f"Decoded audio too short ({n_frames} SNAC frames)")

                wav_path = sub_dir / f"{sent_id}.wav"
                sf.write(wav_path, wav, TARGET_SR, subtype="PCM_16")
                peak = float(np.max(np.abs(wav), initial=0.0))
                rms = float(np.sqrt(np.mean(np.square(wav, dtype=np.float64))))
                clipped = int(np.sum(np.abs(wav) >= 0.999))
                est_snr = compute_snr_db(wav, TARGET_SR)
                row_info = {
                    "model": tag,
                    "voice": voice,
                    "sentenceId": sent_id,
                    "file": str(wav_path.relative_to(SAMPLES_OUT_DIR)),
                    "kashmiri": norm_text,
                    "seconds": round(len(wav) / TARGET_SR, 3),
                    "snacFrames": n_frames,
                    "hitEosCleanly": hit_eos,
                    "peak": round(peak, 4),
                    "rms": round(rms, 4),
                    "clippedSamples": clipped,
                    "estimatedSnrDb": round(est_snr, 2),
                }
            except Exception as exc:
                row_info = {
                    "model": tag,
                    "voice": voice,
                    "sentenceId": sent_id,
                    "kashmiri": norm_text,
                    "error": repr(exc),
                }
            eval_rows.append(row_info)
            print(" ", row_info, flush=True)

    del snac_cpu
    ft_ok = [r for r in eval_rows if r.get("model") == "finetuned" and "error" not in r]
    if len(ft_ok) < len(BENCHMARK_SENTENCES):
        raise RuntimeError(f"Too many fine-tuned evaluation failures: only {len(ft_ok)} succeeded")

    eval_report = {
        "baseModel": BASE_MODEL_ID,
        "decoding": {"seed": SEED, "temperature": 0.55, "top_p": 0.92, "repetition_penalty": 1.12},
        "fineTunedSuccessCount": len(ft_ok),
        "samples": eval_rows,
        "humanReviewRequired": True,
    }
    (SAMPLES_OUT_DIR / "evaluation-report.json").write_text(
        json.dumps(eval_report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return eval_report


def main() -> None:
    use_bf16, compute_dtype = assert_cuda_single_gpu()
    device = "cuda:0"
    WORKING_DIR.mkdir(parents=True, exist_ok=True)

    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL_ID)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = PAD_TOKEN

    curated = load_curated_from_disk(CURATED_DIR) if AUTO_RESUME else None
    if curated is not None:
        print(
            f"[Resume] Loaded curated SNAC dataset from {CURATED_DIR} "
            f"(train={len(curated['train'])}, val={len(curated['val'])})",
            flush=True,
        )
    else:
        snac_model = SNAC.from_pretrained(SNAC_MODEL_ID).eval().to(device)
        feat_extractor = Wav2Vec2FeatureExtractor.from_pretrained(WAVLM_MODEL_ID)
        wavlm_model = AutoModelForAudioXVector.from_pretrained(WAVLM_MODEL_ID).eval().to(device)

        curated = curate_all_studio_data(tokenizer, snac_model, feat_extractor, wavlm_model, device)

        # Free curation models before loading Llama-3.2-3B
        del snac_model, feat_extractor, wavlm_model
        gc.collect()
        torch.cuda.empty_cache()

    print(f"[Training] Loading {BASE_MODEL_ID} ({compute_dtype})...", flush=True)
    model = AutoModelForCausalLM.from_pretrained(
        BASE_MODEL_ID,
        torch_dtype=compute_dtype,
        attn_implementation="sdpa",
    ).to(device)

    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()

    lora_cfg = LoraConfig(
        r=32,
        lora_alpha=64,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    if not use_bf16:
        for param in model.parameters():
            if param.requires_grad:
                param.data = param.data.float()
    model.print_trainable_parameters()

    train_ds = CuratedSvaraDataset(curated["train"])
    val_ds = CuratedSvaraDataset(curated["val"])
    collator = SvaraDataCollator(pad_token_id=PAD_TOKEN)
    time_cb = TimeLimitCallback(MAX_TRAIN_SECONDS)

    CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True)
    LORA_OUT_DIR.mkdir(parents=True, exist_ok=True)

    train_args = TrainingArguments(
        output_dir=str(CHECKPOINTS_DIR),
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=16,
        num_train_epochs=TTS_EPOCHS,
        learning_rate=5e-5,
        lr_scheduler_type="cosine",
        warmup_ratio=0.06,
        weight_decay=0.01,
        max_grad_norm=1.0,
        optim="adamw_torch",
        fp16=not use_bf16,
        bf16=use_bf16,
        eval_strategy="steps",
        eval_steps=EVAL_SAVE_STEPS,
        save_strategy="steps",
        save_steps=EVAL_SAVE_STEPS,
        save_total_limit=2,
        save_only_model=SAVE_ONLY_MODEL,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        logging_steps=20,
        report_to="none",
        dataloader_num_workers=0,
        remove_unused_columns=False,
        seed=SEED,
    )

    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=collator,
        callbacks=[time_cb],
    )

    latest_ckpt = find_latest_checkpoint(CHECKPOINTS_DIR) if AUTO_RESUME else None
    baseline_path = WORKING_DIR / "baseline-eval.json"
    if latest_ckpt is not None and baseline_path.is_file():
        eval_loss_before = float(json.loads(baseline_path.read_text(encoding="utf-8"))["eval_loss_before"])
        print(f"[Resume] Restoring from {latest_ckpt}; baseline eval_loss_before={eval_loss_before:.4f}", flush=True)
    else:
        print("[Training] Running baseline evaluation...", flush=True)
        baseline_metrics = trainer.evaluate()
        eval_loss_before = float(baseline_metrics["eval_loss"])
        baseline_path.write_text(json.dumps({"eval_loss_before": eval_loss_before}, indent=2), encoding="utf-8")
        print(f"[Training] eval_loss_before={eval_loss_before:.4f}", flush=True)

    train_result = trainer.train(resume_from_checkpoint=str(latest_ckpt) if latest_ckpt is not None else None)
    final_metrics = trainer.evaluate()
    eval_loss_after = float(final_metrics["eval_loss"])
    print(
        f"[Training] Finished step={trainer.state.global_step} "
        f"eval_loss_before={eval_loss_before:.4f} eval_loss_after={eval_loss_after:.4f}",
        flush=True,
    )

    model.save_pretrained(LORA_OUT_DIR)
    tokenizer.save_pretrained(LORA_OUT_DIR)
    write_inference_and_license_files()

    for param in model.parameters():
        param.data = param.data.to(compute_dtype)

    eval_report = run_side_by_side_eval(model, tokenizer)

    training_report = {
        "baseModel": BASE_MODEL_ID,
        "method": "FP16 LoRA (r=32, alpha=64)" if not use_bf16 else "BF16 LoRA (r=32, alpha=64)",
        "voices": [VOICE_KTTS, VOICE_RASA_MALE, VOICE_RASA_FEMALE],
        "epochsConfigured": TTS_EPOCHS,
        "globalSteps": int(trainer.state.global_step),
        "stoppedByTimeCap": time_cb.stopped_early,
        "bestModelCheckpoint": trainer.state.best_model_checkpoint,
        "metrics": {
            "eval_loss_before": round(eval_loss_before, 4),
            "eval_loss_after": round(eval_loss_after, 4),
            "train_loss": round(float(getattr(train_result, "training_loss", 0.0) or 0.0), 4),
        },
        "curation": curated["report"],
        "evaluation": {
            "fineTunedSuccessCount": eval_report["fineTunedSuccessCount"],
            "reportFile": "evaluation-report.json",
        },
        "productionDeployed": False,
        "humanReviewRequired": True,
    }
    (LORA_OUT_DIR / "training-report.json").write_text(
        json.dumps(training_report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (WORKING_DIR / "training-report.json").write_text(
        json.dumps(training_report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    shutil.copy2(CURATED_DIR / "curation-report.json", LORA_OUT_DIR / "curation-report.json")
    shutil.copy2(CURATED_DIR / "curation-report.json", SAMPLES_OUT_DIR / "curation-report.json")

    # Clean transient checkpoints and caches before packaging output zips
    shutil.rmtree(CHECKPOINTS_DIR, ignore_errors=True)
    shutil.rmtree("/tmp/hf_cache", ignore_errors=True)
    shutil.rmtree("/tmp/bolbosh_shards", ignore_errors=True)
    shutil.rmtree("/tmp/ktts_shards", ignore_errors=True)

    lora_zip = WORKING_DIR / "kashmiri-svara-studio-v1-lora.zip"
    samples_zip = WORKING_DIR / "kashmiri-svara-studio-v1-samples.zip"
    with zipfile.ZipFile(lora_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(LORA_OUT_DIR.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(LORA_OUT_DIR))
    with zipfile.ZipFile(samples_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(SAMPLES_OUT_DIR.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(SAMPLES_OUT_DIR))

    print(f"[Done] LoRA zip: {lora_zip} ({lora_zip.stat().st_size} bytes)", flush=True)
    print(f"[Done] Samples zip: {samples_zip} ({samples_zip.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
