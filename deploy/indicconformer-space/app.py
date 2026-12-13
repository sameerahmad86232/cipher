import os
import subprocess
import tempfile
import threading
from functools import lru_cache

import gradio as gr
import numpy as np
import torch
from transformers import AutoModel

MODEL_ID = "ai4bharat/indic-conformer-600m-multilingual"
MODEL_LOCK = threading.Lock()

@lru_cache(maxsize=1)
def load_model():
    token = os.environ.get("HF_TOKEN")
    if not token:
        raise RuntimeError("Set the HF_TOKEN Space secret after accepting the model access conditions.")
    return AutoModel.from_pretrained(MODEL_ID, trust_remote_code=True, token=token)

def transcribe_indicconformer(audio_path):
    if not audio_path:
        raise gr.Error("Choose or record a Kashmiri audio sample.")
    # Decode common browser and upload formats, cap decoded audio at 30 seconds.
    try:
        decoded = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", audio_path,
             "-t", "30.1", "-ar", "16000", "-ac", "1",
             "-f", "f32le", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=20,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        raise gr.Error("Could not decode this audio file.") from None
    samples = np.frombuffer(decoded, dtype="<f4").copy()
    if not samples.size or samples.size > 30 * 16000:
        raise gr.Error("Use an audio sample up to 30 seconds long.")
    wav = torch.from_numpy(samples).unsqueeze(0)
    with MODEL_LOCK, torch.inference_mode():
        text = str(load_model()(wav, "ks", "rnnt")).strip()
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        raise gr.Error("Model returned unexpected script; no transliteration was applied.")
    return text

with gr.Blocks(delete_cache=(3600, 3600)) as demo:
    gr.Markdown("# Cipher · Kashmiri speech-to-text\nIndicConformer 600M, Kashmiri (ks), RNNT. Audio is sent to this service for inference; verify the generated transcription.")
    audio = gr.Audio(sources=["microphone", "upload"], type="filepath", label="Kashmiri audio (up to 30 seconds)")
    output = gr.Textbox(label="Kashmiri transcription", rtl=True)
    gr.Button("Transcribe").click(transcribe_indicconformer, inputs=audio, outputs=output, api_name="transcribe_indicconformer", concurrency_limit=1)

if __name__ == "__main__":
    demo.queue(max_size=8).launch(max_file_size="3mb")
