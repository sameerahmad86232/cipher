I built a prototype that takes spoken Valley Kashmiri and returns an English translation.

Pipeline: audio → IndicConformer (ks / RNNT) → kas_Arab text cleanup → NLLB-200 INT8 → English.

The demo supports voice uploads and typed Kashmiri. I’m looking for feedback on everyday phrases, transcription errors, and translation quality.

Try the live demo: https://f3c582d2d57e4a05d2.gradio.live/

Experimental demo; the link is temporary.
