---
title: Cipher Kashmiri STT
sdk: gradio
sdk_version: 5.49.1
app_file: app.py
license: mit
---

# Cipher Kashmiri STT

Deployment source for a dedicated public Hugging Face Space under the existing
Sameer0313 account, named `cipher-kashmiri-stt`. The website proxy only calls
`https://sameer0313-cipher-kashmiri-stt.hf.space` and does not forward its HF token
to this service.

1. Accept the model's access conditions at
   https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual.
2. Create the Gradio Space and upload the contents of this directory to its root.
3. Add a read-only `HF_TOKEN` in Space Settings → Secrets. Never commit it.
4. Start with free CPU hardware to test the ONNX runtime. Verify actual load,
   latency and native-script output; GPU/ZeroGPU compatibility is not assumed.
5. Confirm that `/gradio_api/info` advertises `/transcribe_indicconformer`.
   Test using a known 16 kHz Kashmiri recording and compare against a reviewed
   transcript before deploying the website changes.

Inference uses exactly `ks` and `rnnt`, with ONNX Runtime 1.20.1, no
Devanagari transliteration, no substitution of Whisper, and no transcription
training. The website uses its existing conservative text cleanup and labels
the selected model in exported corrections. The app is not yet deployed or
benchmarked; the endpoint is disabled on the website until it is advertised.
