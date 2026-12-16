# Cipher Kashmiri Voice → English demo

A small Gradio app for testing spoken Valley Kashmiri and typed Perso-Arabic Kashmiri text with an English translation.

## Pipeline

Audio is converted to 16 kHz mono WAV with FFmpeg, transcribed by IndicConformer 600M using the Kashmiri `ks` RNNT decoder, post-processed for `kas_Arab` NFC and known subword splits, normalized for translation, then translated by the Stage 2b CTranslate2 INT8 model with beam size 4.

## Run locally

1. Download the **Stage 2b** `ct2_int8_ks2en_stage2b` folder from the Kaggle output linked below. Keep the model files out of this source repo.
2. Install FFmpeg and Python 3.10+.
3. Install the Python packages:

   ```bash
   pip install -r requirements.txt
   ```

4. Place the model folder next to `app.py`, or set `KASHMIRI_CT2_DIR` to its path.
5. Set `HF_TOKEN` only if the IndicConformer model requires authentication for your account, then run:

   ```bash
   python app.py
   ```

The first launch may download and cache the NLLB tokenizer into the CTranslate2 folder. The app prints a translation smoke-test result before opening Gradio.

## Stage 2b model artifact

The exact Stage 2b INT8 export is in the output of [kas_Arab_NLLB200_Stage2b_Spoken_Polish, version 381287845](https://www.kaggle.com/code/sameerahmadnajar/kas-arab-nllb200-stage2b-spoken-polish/output?scriptVersionId=381287845). The output includes `config.json`, `model.bin` (~623 MB), and `shared_vocabulary.json`.

**The weights are not included in this GitHub source folder.** A public Hugging Face Space still needs the Stage 2b weights in a public model repo, plus any required Hugging Face token configured as a Space secret. The existing private `cipher-ks2en-nllb-6440-backup` is a different checkpoint and is not used here.

## Privacy and licensing

Audio uploaded to a running demo is processed by that demo's host; do not upload recordings you do not have permission to share. This source folder contains no recordings or evaluation transcripts. The repository root license applies to project-authored code and documentation only; model weights and third-party models retain their own license terms. The NLLB-derived translator is for non-commercial use under its upstream terms; review the upstream model cards before redistribution or deployment.

## Links

- Source repository: [Cipher](https://github.com/sameerahmad86232/cipher)
- Stage 2b Kaggle output: [version 381287845](https://www.kaggle.com/code/sameerahmadnajar/kas-arab-nllb200-stage2b-spoken-polish/output?scriptVersionId=381287845)
