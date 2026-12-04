# Cipher Space backend reliability patch

Base: [Sameer0313/Koshur_lughat at 68b5075](https://huggingface.co/spaces/Sameer0313/Koshur_lughat/tree/68b5075d5b0db9fd0ec645a58c5d25298b4d3d39).
The Space slug contains an underscore. Its runtime hostname renders it as a hyphen.

## Finding
The standard translation endpoint and the chatbot call the same NLLB pipeline. The code mutates the language on one global fast tokenizer, while the translation and chat Gradio listeners use independent default queues. The existing LRU cache does not serialize concurrent misses. A guarded section now serializes setting the source language, encoding, generation, and decoding per chunk. This addresses a confirmed race in the source consistent with the reported “Already borrowed” exception; the full production error has not been traced to this exact line. The patch also sends genuine Gradio errors rather than returning exception text as a successful translation, and preserves the successful five-field output.

## Verify against the source
In a scratch copy at the revision above:
```sh
cp server.py server.before.py
patch -p1 < /path/to/Cipher-Space-Backend.patch
python -m py_compile server.py
python /path/to/test_space_translation.py --legacy server.before.py --fixed server.py -v
```

Four offline tests passed using the real handler functions and a controlled fake tokenizer/model. The unpatched function fails under contention in this test; the patched function completes both directions without crossing their language codes. A model failure produces a safe error and the lock is released for subsequent requests. The patch dry-run and application were also verified.

## Before deployment
On an owner-controlled staging copy, use actual NLLB weights to check both directions and chat/translate overlap, including cache misses, five fields on success, and abort/error behavior. Confirm latency and queuing before deploying. The website changes are in this Cipher branch. This folder’s patch applies only to the Hugging Face Space, not to the Cipher website. This work did not change production, did not train a model, and did not change upstream rate limits.
