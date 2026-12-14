# Bolbosh Pro — High-Naturalness Kashmiri TTS Pipeline

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/sameerahmad86232/cipher/blob/main/colab-bolbosh-pro-tts.ipynb)

Bolbosh Pro upgrades the open [GAASH-Lab/Bolbosh](https://github.com/gaash-lab/Bolbosh) Matcha-TTS system for substantially cleaner timbre, prosody, and vowel accuracy while keeping Bolbosh's fast non-autoregressive inference speed.

---

## Architecture Overview

```mermaid
flowchart LR
    T["Kashmiri Input Text"] --> VR["Kashmiri Vowel Restorer (ONNX, conservative mode)"]
    VR -->|"Short vowels restored (َ ِ ُ)"| KN["KashmiriNormalizer + Symbol Tokenizer"]
    KN --> M["Two-Stage Fine-Tuned Bolbosh Matcha-TTS (24 ODE steps)"]
    M -->|"80-bin 22.05 kHz log-mel"| BV["BigVGAN v2 22 kHz (GTA Fine-Tuned)"]
    BV --> PP["Silence Trim + -1 dBFS Safety Norm"]
    PP --> W["22.05 kHz Studio WAV"]
```

### Key Upgrades Over Stock Bolbosh
1. **Conservative Kashmiri Short-Vowel Restoration** ([`kashmiri_vowel_restorer.py`](../scripts/kashmiri_vowel_restorer.py)):
   Uses the fine-tuned 3.3M-parameter ONNX character tagger in `public/models/kashmiri-diacritic-restorer/` to fill missing short vowels (`ِ`, `ُ`, `َ`) on undiacritized text while preserving any diacritics already written by the user.
2. **Audio Hygiene & Studio-Focused Corpus** ([`prepare-bolbosh-pro-data.py`](../scripts/prepare-bolbosh-pro-data.py)):
   Curates commercial-safe `GAASH-Lab/Bolbosh` (CC BY 4.0) Studio RASA speakers (`422` Male, `423` Female) plus 15% high-contrast multi-speaker replay. Applies DC offset removal, 55 Hz high-pass filtering, dynamic RMS silence trimming, active-speech contrast gating, `-20 dBFS` loudness normalization, and exact `256`-sample hop alignment.
3. **Two-Stage Acoustic Fine-Tuning** ([`patch-bolbosh-pro.py`](../scripts/patch-bolbosh-pro.py)):
   - **Stage 1 (`BOLBOSH_TRAIN_STAGE=stage1`)**: Freezes `self.encoder` so the flow-matching decoder and `spk_emb` adapt cleanly to studio acoustics (`lr=2e-5`).
   - **Stage 2 (`BOLBOSH_TRAIN_STAGE=stage2`)**: Unfreezes `proj_m`, `proj_w`, and the top 2 transformer blocks at `lr=5e-6` for natural Kashmiri prosody and rhythm.
4. **BigVGAN v2 + GTA Mel Fine-Tuning** ([`extract-bolbosh-gta-mels.py`](../scripts/extract-bolbosh-gta-mels.py), [`patch-bigvgan-colab.py`](../scripts/patch-bigvgan-colab.py)):
   Replaces `hifigan_univ_v1` with `nvidia/bigvgan_v2_22khz_80band_fmax8k_256x` (exact matching `n_fft=1024`, `hop_size=256`, `fmax=8000`) and adapts it on Bolbosh's Ground-Truth-Aligned (GTA) mel spectrograms.

---

## Colab GPU Tier Guide

| Colab GPU | VRAM | Matcha Batch | BigVGAN Segment / Batch | Approx. End-to-End Time |
| --- | --- | --- | --- | --- |
| **T4** (Free) | 15 GB | 16 | 16,384 / 4 | ~2.5–3.5 hrs |
| **L4** | 22.5 GB | 24 | 32,768 / 4 | ~1.5–2 hrs |
| **A100** | 40–80 GB | 32 | 65,536 / 8 | ~45–60 min |

All checkpoints and A/B listening samples are mirrored automatically to Google Drive (`/content/drive/MyDrive/bolbosh-pro-tts`) so progress survives Colab runtime disconnects.

---

## Licensing & Attribution

| Component | Upstream | License |
| --- | --- | --- |
| Acoustic Model | `GAASH-Lab/Bolbosh` & `GAASH-Lab/Bolbosh-checkpoint` | MIT |
| Training Corpus | `GAASH-Lab/Bolbosh` dataset (RASA + IndicVoices-R) | CC BY 4.0 |
| Vocoder | `nvidia/bigvgan_v2_22khz_80band_fmax8k_256x` | MIT |
| Vowel Restorer | Adapted from `Aju360/kathe-r11-restorer` on Kashmiri Wikipedia | CC BY-SA 4.0 (Apache-2.0 upstream) |

---

## Promotion Gate

Do **not** replace `api/tts.js` in production until you run Cell 9 (`bolbosh_pro_infer.py --ab-eval`) in Colab and verify by native-speaker listening across `listening-gallery.html` that `04_bolbosh_pro_bigvgan_gta` beats `01_stock_hifigan` and `02_official_bigvgan_zeroshot` in pronunciation accuracy, naturalness, and artifact-free audio.
