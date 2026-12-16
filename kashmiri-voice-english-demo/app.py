"""Interactive Kashmiri kas_Arab speech/text -> English test app.

Place ct2_int8_ks2en_stage2b beside this file or set KASHMIRI_CT2_DIR.
Install requirements_test_my_kashmiri.txt and the ffmpeg system binary.
Set HF_TOKEN if Hugging Face requires authentication for the STT model.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

import ctranslate2
import gradio as gr
import numpy as np
import soundfile as sf
import torch
from transformers import AutoModel, AutoTokenizer

HERE = Path(__file__).resolve().parent
CT2_DIR = Path(os.environ.get("KASHMIRI_CT2_DIR", HERE / "ct2_int8_ks2en_stage2b")).expanduser().resolve()
HF_TOKEN = os.environ.get("HF_TOKEN") or None
TOKENIZER_ID = "facebook/nllb-200-distilled-600M"
STT_ID = os.environ.get("KASHMIRI_STT_MODEL", "ai4bharat/indic-conformer-600m-multilingual")
STT_LOCAL_ONLY = os.environ.get("KASHMIRI_STT_LOCAL_ONLY", "0").lower() in {"1", "true", "yes"}

SPLIT_FIXES = [
    (r"\b\u0633\s+\u062a\u06cd\b", "\u0633\u06ed\u062a\u06cd"),
    (r"\b\u06a9\s+\u062a\u06cc\u0627\u06c1\b", "\u06a9\u0655\u062a\u06cc\u065b\u0627\u06c1"),
    (r"\b\u06a9\s+\u062a\u0650\u0633\b", "\u06a9\u0655\u062a\u0650\u0633"),
    (r"\b\u06cc\u0650\u06a9\u06be\s+\u06c1\u0627\b", "\u06cc\u0650\u06a9\u06be\u0627"),
    (r"\b\u067e\u066e\s+\u0646\b", "\u067e\u066e\u06ea\u0646"),
    (r"\b\u06af\u0631\u065a\s+\u06a9\u0627\u0646\b", "\u06af\u0631\u06cc\u06a9\u0627\u0646"),
    (r"\b\u06cc\u06cc\s+\u0632\u0650\b", "\u06cc\u06cc\u0632\u0650"),
    (r"\b\u06cc\s+\u0632\u0650\b", "\u06cc\u0632\u0650"),
]
DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u06D6-\u06ED]")


def postprocess_kas_arab(text: str) -> str:
    """NFC-normalize ASR display text and repair known subword splits."""
    s = unicodedata.normalize("NFC", text or "").replace("\u0640", "").strip()
    s = re.sub(r"\u066e\s+(?=[\u0600-\u06FF])", "\u066e\u06ea", s)
    for pattern, replacement in SPLIT_FIXES:
        s = re.sub(pattern, replacement, s)
    return re.sub(r"\s+", " ", s).strip()


def norm_ks_light(text: str) -> str:
    """Same light canonical source normalization used for Stage 2b inference."""
    s = DIACRITICS_RE.sub("", postprocess_kas_arab(text))
    s = (s.replace("\u0623", "\u0627").replace("\u0672", "\u0627")
           .replace("\u06cd", "\u06cc").replace("\u066e", "\u06cc")
           .replace("\u06c2", "\u06c1"))
    return re.sub(r"\s+", " ", s).strip()


def load_nllb_tokenizer() -> Any:
    if not CT2_DIR.is_dir():
        raise FileNotFoundError(
            f"CTranslate2 model folder not found: {CT2_DIR}\n"
            "Download ct2_int8_ks2en_stage2b from Kaggle Version #1 -> Output, "
            "or set KASHMIRI_CT2_DIR to its location."
        )
    try:
        tok = AutoTokenizer.from_pretrained(str(CT2_DIR), src_lang="kas_Arab", local_files_only=True)
    except (OSError, ValueError):
        tok = AutoTokenizer.from_pretrained(TOKENIZER_ID, src_lang="kas_Arab", token=HF_TOKEN)
        tok.save_pretrained(str(CT2_DIR))
    tok.src_lang = "kas_Arab"
    return tok


def load_models():
    tok = load_nllb_tokenizer()
    translator = ctranslate2.Translator(str(CT2_DIR), device="cpu", compute_type="int8")
    stt_model = AutoModel.from_pretrained(
        STT_ID, trust_remote_code=True, token=HF_TOKEN, local_files_only=STT_LOCAL_ONLY
    )
    stt_model.eval()
    return tok, translator, stt_model


tok, translator, stt_model = load_models()


def translate_ks2en(kas_text: str) -> str:
    clean = norm_ks_light(kas_text)
    if not clean:
        return ""
    tok.src_lang = "kas_Arab"
    src_tokens = tok.convert_ids_to_tokens(tok.encode(clean, add_special_tokens=True))
    result = translator.translate_batch(
        [src_tokens], target_prefix=[["__eng_Latn__"]], beam_size=4, max_decoding_length=128
    )[0]
    hypothesis = result.hypotheses[0]
    if hypothesis and hypothesis[0] in {"__eng_Latn__", "eng_Latn"}:
        hypothesis = hypothesis[1:]
    return tok.decode(tok.convert_tokens_to_ids(hypothesis), skip_special_tokens=True).strip()


def _as_text(result: Any) -> str:
    while isinstance(result, (tuple, list)) and result:
        result = result[0]
    if isinstance(result, str):
        return result
    if hasattr(result, "item"):
        result = result.item()
    return str(result)


def _convert_to_wav16k(audio_path: str) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required. Install ffmpeg and ensure it is on PATH.")
    fd, wav_path = tempfile.mkstemp(prefix="kas_", suffix="_16k.wav")
    os.close(fd)
    try:
        subprocess.run(
            [ffmpeg, "-nostdin", "-y", "-i", audio_path, "-ar", "16000", "-ac", "1", "-f", "wav", wav_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True, text=True,
        )
    except Exception:
        Path(wav_path).unlink(missing_ok=True)
        raise
    return wav_path


def run_voice(audio_path: str | None) -> tuple[str, str]:
    if not audio_path:
        return "", ""
    wav_path = _convert_to_wav16k(audio_path)
    try:
        audio, sample_rate = sf.read(wav_path, dtype="float32")
        if sample_rate != 16000:
            raise RuntimeError(f"Expected 16 kHz audio after conversion; got {sample_rate} Hz.")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        with torch.inference_mode():
            raw = stt_model(torch.from_numpy(np.asarray(audio)).unsqueeze(0), "ks", "rnnt")
        ks_display = postprocess_kas_arab(_as_text(raw))
        return ks_display, translate_ks2en(ks_display)
    finally:
        Path(wav_path).unlink(missing_ok=True)


def build_demo() -> gr.Blocks:
    with gr.Blocks(title="Cipher Kashmiri Voice -> English") as demo:
        gr.Markdown("## Cipher Kashmiri Voice -> English")
        with gr.Tab("Voice"):
            audio = gr.Audio(sources=["microphone", "upload"], type="filepath",
                             label="Record or upload Kashmiri (.wav / .m4a / .mp3)")
            button = gr.Button("Transcribe & Translate")
            kas_out = gr.Textbox(label="Kashmiri (kas_Arab)")
            en_out = gr.Textbox(label="English")
            button.click(run_voice, inputs=audio, outputs=[kas_out, en_out])
        with gr.Tab("Text"):
            kas_text = gr.Textbox(label="Kashmiri (kas_Arab)", lines=3)
            translate_button = gr.Button("Translate")
            en_text = gr.Textbox(label="English")
            translate_button.click(translate_ks2en, inputs=kas_text, outputs=en_text)
    return demo


if __name__ == "__main__":
    smoke = translate_ks2en("دُکان چھِ آز بند")
    if not smoke:
        raise RuntimeError("Translator smoke test returned an empty translation.")
    print("Translator smoke test:", smoke)
    print("IndicConformer STT model loaded:", type(stt_model).__name__)
    share = os.environ.get("GRADIO_SHARE", "0").lower() in {"1", "true", "yes"}
    build_demo().launch(share=share)
