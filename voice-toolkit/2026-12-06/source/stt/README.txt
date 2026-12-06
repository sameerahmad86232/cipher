Cipher Kashmiri speech-to-text pilot
===================================
Input: an audio file. Output: Kashmiri text in Perso-Arabic script.
This prototype runs locally on CPU. It wraps a pretrained recognizer,
not a new model trained on the recordings. No recordings or model
weights are bundled in this toolkit.

1. Install Python 3.10–3.12 and ffmpeg; ensure ffmpeg is on PATH.
2. From this folder: python -m pip install -r requirements.txt
3. Run: python fetch_model.py
   Fetches the pinned 187 MB Aazu34/kashmiri-asr-ctc model from Hugging Face.
   Review the author's terms before redistribution or product use.
4. Run: python recognize.py path/to/recording.m4a
5. To test optional filtering: python recognize.py --denoise path/to/recording.m4a

Internet access is needed to install packages/download the model, not for
transcription. The script never sends your recording across the network.
Source model: https://huggingface.co/Aazu34/kashmiri-asr-ctc

Optional: unzip the private recording package beside the toolkit so its
dataset directory is next to recognize.py. Then run python recognize.py --audit.
The prompts are not verified labels. The metrics are for spot-checking,
not a published accuracy score or a validated training run.
