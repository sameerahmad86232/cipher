# Kashmiri-Zaan evaluation data

This is the Universal Dependencies Kashmiri-Zaan treebank, pinned to upstream
commit `064e9a065f6de45e5a21295910458d62c7e60016` (UD v2.19). It contains 180
Perso-Arabic Kashmiri sentences with English translations and manual linguistic
annotations. The source README describes 80 sentences from Kashmiri Wikipedia
and 100 examples from Omkar N. Koul's *Kashmiri: A Grammatical Sketch*.

The upstream data is licensed CC BY-SA 4.0. Preserve attribution and share-alike
terms for any redistribution. See `LICENSE.txt` and `UPSTREAM-README.md`.

`evaluation.jsonl` is generated from the CoNLL-U file by
`scripts/import-ud-kashmiri-evaluation.py`. It is evaluation-only and must not
be included in training. The importer removes exact English- or Kashmiri-side
sentence overlaps with the approved, Hadith-approved, OPUS-silver, and prepared
training files present locally. The manifest records which files were checked.
The UD translations and grammar examples have not been reviewed by the Cipher
owner; ask a Kashmiri speaker to review before treating scores as authoritative.

Source: https://github.com/UniversalDependencies/UD_Kashmiri-Zaan/tree/064e9a065f6de45e5a21295910458d62c7e60016
