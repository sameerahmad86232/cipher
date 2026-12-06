# Cipher Kashmiri voice toolkit backup · 6 December 2026

This is source only. No recordings, private transcriptions, speaker adapters, downloaded model binaries, or checkpoints are in this branch.

- `source/stt/`: CPU speech recognition toolkit. Install its requirements and FFmpeg, run its fetch script to retrieve the referenced base recognizer, then pass an audio file to `recognize.py`.
- `source/tts/`: Experimental Rasa data preparation, Matcha/Bolbosh smoke-run, longer-run, resume and preview scripts; these are research snapshots, not a production trainer. Obtain the upstream [Bolbosh source](https://github.com/gaash-lab/Bolbosh/tree/7435b77029a691cc00a335356013ca6ee78f794a) and install its dependencies. The scripts expect the upstream checkout and local weights/data beside them. Upstream model and dataset rights apply independently; see the included attribution.

The separate private 6,188-sentence translation training output remains on Kaggle, not in this Git branch.
