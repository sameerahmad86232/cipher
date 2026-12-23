# Uqab 1.2 — Knowledge Base v2, Hybrid RAG, Abstention & Fact-Check Upgrade

This branch (`uqab-12-kb-rag-pipeline`) implements all four accuracy pillars while leaving `uqab-10-qwen35-9b`, `data/uqab_10/`, and `outputs/uqab_10/` completely untouched.

## 1. Expanded Verified Knowledge Base (`8,558` → **`51,705` cards + `20,549` dictionary entries + `56,557` transliteration pairs**)
Built by [`scripts/build_uqab12_kb.py`](../scripts/build_uqab12_kb.py) from:
- Existing curated [`uqab-chat/data/rag_docs.json`](../uqab-chat/data/rag_docs.json) (`8,327` unique cards after dedup: grammar, culture, history, heritage, crafts, literature, proverbs, wiki, poems)
- Complete `ks.wikipedia.org` (**Dec 1, 2026 XML dump + live edits through Dec 23, 2026**): `12,204` mainspace articles (`1,004,384` prose words), `3,455` infoboxes (`30,302` facts), `311` tables (`12,263` rows), `4,844` redirect aliases, `1,560` categories — under [`data/uqab_11/expansion_round3/ks_wikipedia_complete/`](../data/uqab_11/expansion_round3/ks_wikipedia_complete/)
- Round 3 open-licensed corpora (`ai4bharat/Rasa` CC-BY 4.0 mirror, `google/smol` CC-BY 4.0, `openlanguagedata/oldi_seed` CC BY-SA 4.0, `ai4bharat/IndicCorpV2` CC0-1.0, `en.wiktionary.org` gold usage examples) — under [`data/uqab_11/expansion_round3/`](../data/uqab_11/expansion_round3/)
- Rounds 4–5: `1,475` sanitized Kashmir culture/history/geography/travel cards (`en.wikipedia.org` & `en.wikivoyage.org`, CC BY-SA 4.0, `lang: "en"` RAG-only), `42` Wiktionary forms, `712` `meta.wikimedia.org` `ks-Arab` paragraphs (`mpw=0.958`), `97` cached `ks.vikaspedia.in` paragraphs (`mpw=1.155`), and **`56,557` `ai4bharat/Aksharantar` `ks-Arab` ↔ Roman transliteration pairs**
- Round 6: **`3,282` sanitized Wikipedia Vital Articles Level 4 Science/Health/Tech/Math/AI reference cards** (`1,355` biology & health, `960` physical sciences, `620` technology, `256` mathematics, `90` extra AI/CS/climate/health, `1` general — `lang: "en"`, CC BY-SA 4.0, RAG-only) — under [`data/uqab_11/expansion_round6/`](../data/uqab_11/expansion_round6/)
- Unified store: [`data/uqab_11/knowledge_base_v2/cards.jsonl`](../data/uqab_11/knowledge_base_v2/cards.jsonl) (`51,705` cards, **`0` script/NFC errors** on all newly added cards)
- Compact Vercel bundle: [`uqab-chat/data/rag_docs_v2.json`](../uqab-chat/data/rag_docs_v2.json) (`30.85 MB`) + [`uqab-chat/data/rag_aliases.json`](../uqab-chat/data/rag_aliases.json) (`3,395` Kashmiri spelling redirect aliases)

## 2. Hybrid Retrieval + Reranking + Citations
- **Node.js (`uqab-chat/api/_rag.js`)**: Automatically loads `rag_docs_v2.json` (fallback: `rag_docs.json`) + `rag_aliases.json`. Combines BM25 keyword search, cross-lingual + Wikipedia redirect alias expansion, optional dense embedding **Reciprocal Rank Fusion (RRF)** (`UQAB_EMBED_URL` + `rag_embeddings.bin`), second-stage reranking (exact title, phrase, char-3gram overlap, tier/card boosts), and exact citations (`src`, `title`, `url`, `license`, `score`, `confidence`).
- **Python (`scripts/uqab_hybrid_rag.py`)**: Full CLI/Modal pipeline with optional `BAAI/bge-m3` embeddings (`--build-embeddings BAAI/bge-m3`) and `BAAI/bge-reranker-v2-m3` cross-encoder reranking.

## 3. Abstention ("I Don't Know")
- Runtime gate in `_rag.js` and `chat.js` returns `abstained: true` when no card clears `RAG_MIN_SCORE` (default `4.2`). Set `STRICT_GROUNDED_ONLY=true` in Vercel to short-circuit with an honest Kashmiri/English refusal without calling the GPU.
- Seed training sets for Uqab 1.2 under [`data/uqab_11/uqab_12_abstention/`](../data/uqab_11/uqab_12_abstention/): `abstention_sft.jsonl` (`16` rows) and `abstention_dpo.jsonl` (`16` preference pairs), built by [`scripts/build_abstention_data.py`](../scripts/build_abstention_data.py).

## 4. Fact-Check Pass
- [`uqab-chat/api/_factcheck.js`](../uqab-chat/api/_factcheck.js) and [`scripts/uqab_factcheck.py`](../scripts/uqab_factcheck.py) verify years, numbers/quantities, and proper names in the draft answer against retrieved card(s) before returning (`factCheck`, `uiCard.verified`, `uiCard.citations`, `uiCard.warnings`). Digit normalization handles `٠-٩` / `۰-۹` ↔ `0-9`.

## Optional Environment Variables (`uqab-chat`)
- `RAG_MIN_SCORE` (default `4.2`) — minimum reranked relevance score before abstaining
- `STRICT_GROUNDED_ONLY=true` — immediately return the abstention card when no verified card matches
- `UQAB_EMBED_URL` — optional query-embedding endpoint paired with `rag_embeddings.bin` + `rag_embeddings_meta.json`

## Pre-Training Checklist Before Uqab 1.2 Fine-Tuning
- Run local-only dedup against any untracked local `hf_perso_arabic_v2`, `heldout_probes.jsonl`, and `kashmiri_native_bench.jsonl` files.
- Place `google/smol:smolsent_en_ks` (`834` rows) in **`sft_silver`**, not `sft_gold`.
- Build dense embeddings on GPU:
  `python3 scripts/uqab_hybrid_rag.py --build-embeddings BAAI/bge-m3 --emb-out uqab-chat/data`
