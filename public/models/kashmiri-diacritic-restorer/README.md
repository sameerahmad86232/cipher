# Kashmiri short-vowel restorer

This fixed-length ONNX model inserts kasra, damma, and fatha in generated
Perso-Arabic Kashmiri text. It runs in the browser after neural English→Kashmiri
translation. The 384-character model input uses ID 0 for padding. Vocabulary,
model dimensions, labels, and provenance are in `model-info.json`.

Fine-tuned weights are CC BY-SA 4.0; see `LICENSE.txt` for attribution and the
base checkpoint's Apache-2.0 notice. The matched PyTorch checkpoint and full
training report are in `training-data/kashmiri-diacritic-restorer/`.
