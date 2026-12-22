# Uqab 1.1 — External Kashmiri Sources & OCR Audit Catalog

Collected on branch `data/uqab-11-quality-factory` using the remote browser (`r12a.github.io`, `archive.org`), Wikimedia MediaWiki APIs, and the r12a-v32-aligned Quality Gate (`scripts/kashmiri_qa/`).

## 1. Clean Unicode Corpora Ingested & Quality-Gate Filtered

| Source | License | Fetched | Kept | Avg `marks/word` | Output |
| --- | --- | ---: | ---: | ---: | --- |
| `en.wiktionary.org` (`Category:Kashmiri_lemmas` + proverbs/phrases) | CC BY-SA 4.0 | 1,668 | **1,419** (85.1%) | **1.655** | `data/uqab_11/wikimedia/en_wiktionary_kashmiri_clean.jsonl` |
| `r12a/ks-examples.js` (vocab w/ English gloss) | CC-BY | 1,057 | **452** | **1.479** | `data/uqab_11/r12a/r12a_ks_terms_clean.jsonl` |
| `r12a/ks-examples.js` (aligned Perso-Arabic ↔ Roman/Devanagari/IPA) | CC-BY | 1,057 | **138** | — | `data/uqab_11/r12a/r12a_script_pairs.jsonl` |
| `ks.wikipedia.org` (plain-text extracts, `apfrom="آ"`, stubs removed) | CC BY-SA 4.0 | 3,500 | **1,836** (**640 gold, 1,196 silver**) | **0.932** (117,410 words) | `data/uqab_11/wikimedia/ks_wikipedia_clean.jsonl` |

Consolidated leak-free outputs (deduplicated against existing `clean_lexicon.jsonl` and blocked against `heldout_probes.jsonl`, `ud-kashmiri-zaan`, and `opus-en-ks/evaluation-silver.jsonl`):
- `data/uqab_11/external_lexicon_new.jsonl`: **813** brand-new unique diacritized Kashmiri entries.
- `data/uqab_11/external_sft_expansion.jsonl`: **2,935** SFT rows (`1,829` `wiki_qa_ks`, `813` `en_to_ks_vocab`, `250` `roman_to_ks_vocab`, `43` `dev_to_ks_script`; **7** contamination hits blocked).

## 2. Archive.org Books Audited (DjVu TXT)

- **Kept (`data/uqab_11/archive_books/`)** — clean English/Romanized reference texts:
  - `dli.language.0846.txt` — *Spoken Kashmiri: A Language Course* (Omkar N. Koul, 1987, 183 KB; clean Romanized copula/gender/number drills)
  - `dli.language.0069.txt` — *A Descriptive Study of Kashmiri* (Dr. Roop Krishen Bhat, 1987, 260 KB)
  - `dictionaryofkash00knowrich.txt` — *A Dictionary of Kashmiri Proverbs & Sayings* (J. Hinton Knowles, 1885, Public Domain, 601 KB)
- **Deleted immediately (garbled DjVu OCR, do NOT train on)**:
  - `kathi-menz-kath` (Amin Kamil), `GUCS_kashir-afsani` (M.Z. Aazurdah), `kashmir-literature-history-vol-1-1965` (Rehbar) — Archive.org DjVu shreds Nastaliq ligatures into disjointed letters (`0.001–0.018` marks/word).
  - `dli.language.0066` (*A Course in Kashmiri Language*), `kashmiriessaysonkashmirigram` (Grierson) — garbled Devanagari OCR.

## 3. High-Value Cataloged Sources (Require GPU Nastaliq OCR or PDF Extraction)

- **JKBOSE Official eBooks** (`https://jkbose.jk.gov.in/pages/ebooks.html`) — includes Dec 2026 revised Kashmiri textbooks for **Classes I–X** (Class VI Parts 1–3, Class VII Parts 1–2, VIII, IX, X).
- **Archive.org Dictionaries & Grammars**:
  - *Urdu-Kashmiri Dictionary* Vols. 1–2 (JK Cultural Academy, **CC0 1.0**): `SeSx_urdu-kashmiri-dictionary-vol-1-jk-culture-academy`, `EKmd_urdu-kashmiri-dictionary-vol-2-be-pe-jk-culture-academy`
  - *Kashmiri Dictionary Part III* (JK Cultural Academy, **CC0 1.0**): `KashmiriDictionaryPartIIIJKCulturalAcademy`
  - *Kashmiri-English Dictionary for Second Language Learners* (Koul, Bhat & Raina 2000, **CC BY-NC 4.0** / CC0 mirror): `dli.language.2243`
  - *A Dictionary of the Kashmiri Language* (Grierson & Īśvara Kaula 1932, **Public Domain**): `in.ernet.dli.2015.24175`
  - *A Grammar of the Kashmiri Language* (Wade 1888, **Public Domain**): `agrammarkashmrl00wadegoog`
  - *Modern Kashmiri Grammar* (Koul & Wali 2006): `218-kashmiri`
  - *Kaishrik Grammar* (Shok Shafiq): `dli.ernet.510105`
- **Authoritative Orthography / Unicode Standards (from r12a v32)**:
  - `https://r12a.github.io/scripts/arab/ks.html` & `ks-characters.html`
  - Library of Congress ALA-LC Kashmiri: `https://www.loc.gov/catdir/cpso/romanization/kashmiri.pdf`
  - M.K. Raina Nastaliq Guide: `https://mkraina.com/wp-content/uploads/2020/05/How-to-Read-Write-Kashmiri-in-Nastalique-Script.pdf`
  - Unicode L2/09-176: `https://www.unicode.org/L2/L2009/09176-kashmiri.pdf`
  - Unicode L2/23-241 (Kashmiri Yeh): `https://www.unicode.org/L2/L2023/23241-annot-kashmiri-yeh.pdf`
  - UTR #53 (Arabic Mark Rendering): `https://www.unicode.org/reports/tr53/tr53-9.html`
- **Next Scale-Up Opportunities**:
  1. Run `ingest_wikimedia_ks.py` across the remaining ~8,500 `ks.wikipedia.org` articles and `ks.wiktionary.org` (4,537 entries).
  2. For scanned Nastaliq PDFs (JKBOSE Class I–X, CC0 dictionaries, Amin Kamil, Aazurdah), do **NOT** use Archive.org DjVu or basic Tesseract; use a vision-language/Nastaliq OCR model (e.g., on GPU/Modal) followed by the repo's fine-tuned diacritic restorer (`training-data/kashmiri-diacritic-restorer/restorer_finetuned.pt`) and human spot-review + Phase 1 Quality Gate.
  3. Pull `AI4Bharat/BPCC` (~98K `eng_Latn ↔ kas_Arab` pairs) and `openlanguagedata/flores_plus` once `HF_TOKEN` is configured.
