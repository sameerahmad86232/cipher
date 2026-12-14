#!/usr/bin/env python3
"""Prepare leak-free Continued Pretraining (CPT), Conversational SFT, and Eval
corpora for the Koshur Qwen3 Kashmiri Conversational & Assistant LLM.

Local gold/silver/monolingual sources under `training-data/` are combined with
optional Hugging Face Kashmiri & English replay datasets (`--include-hf`).
Held-out evaluation sentences (OPUS silver eval, UD Zaan eval, owner-reviewed
held-out grammar, and FLORES+ dev/devtest) are strictly excluded from all
training splits via exact normalized text hashing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / "training-data"

ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)
MARKUP_RE = re.compile(r"</?[A-Za-z][^>]*>")
CONTROL_CHARS = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u061c", "\u200e", "\u200f"}
VARIANTS = str.maketrans(
    {
        "ك": "ک",
        "ي": "ی",
        "ى": "ی",
        "أ": "ا",
        "إ": "ا",
        "ٱ": "ا",
    }
)

KASHMIRI_SYSTEM_PROMPT = (
    "تُہۍ چھِو اَکھ مٲہِر کٲشُر مَدَتگار (Koshur AI Assistant)۔ "
    "صرف صاف، قُدرَتی تہٕ صٔحیٖح کٲشُر (یا یَتھ زَبانہِ منٛز صٲرِف پُژھِ) منٛز جَواب دیِو۔ "
    "You are a helpful, accurate Kashmiri conversational assistant fluent in Perso-Arabic Kashmiri, "
    "Roman Kashmiri, English↔Kashmiri translation, and Kashmiri grammar."
)

CHAT_SEED_CONVERSATIONS: list[dict[str, Any]] = [
    {
        "user": "اَلسَلامُ عَلَیکُم، تُہۍ کِتھ پٲٹھۍ چھِو؟",
        "assistant": "وَعَلَیکُمُ السَّلام! بہٕ چھُس بِلکُل ٹھیٖکھ، شُکرِیا۔ تُہۍ کِتھ پٲٹھۍ چھِو؟ کٲشُر زَبانہِ، تَرجَمَس یا کُنہِ تہِ مَوضوٗعَس مُتعلِق کِیا مَدَتھ کَرہٕ؟",
    },
    {
        "user": "تُہۍ کُس چھِو تہٕ کِیا مَدَتھ ہیٚکِو کٔرِتھ؟",
        "assistant": "بہٕ چھُس تُہُنٛد کٲشُر اے آیی مَدَتگار۔ بہٕ ہیٚکہٕ کٲشُر منٛز گَپھ شَپھ کٔرِتھ، اَنٛگریٖزی پؠٹھٕ کٲشُر تہٕ کٲشُر پؠٹھٕ اَنٛگریٖزی تَرجَمہٕ کٔرِتھ، کٲشُر اِملا تہٕ قَواعِد دُرُست کٔرِتھ، تہٕ مَضموٗن یا خَط لیکھِتھ۔",
    },
    {
        "user": "کٲشُر زَبانہِ ہٕنٛز خوٗبصوٗرتی پؠٹھ زٕ تَرے جُملہٕ لیکھِو۔",
        "assistant": "کٲشُر زَبان چھےٚ اَکھ سؠٹھاہ شیٖریٖن تہٕ پرٛانؠو زَبانو منٛز اَکھ زَبان۔ اَتھ منٛز چھےٚ لَل دؠد تہٕ شَیخُ العالَم سٕنٛز شٲعری تہٕ حِکمَتھ مَحفوٗظ۔ اَسہِ پَزِ پَنٕنۍ مٲج زَبان صاف تہٕ فَخرٕ سان بولُن تہٕ لیکھُن۔",
    },
    {
        "user": "Asalamualikum, toh kyazi chiv kashur parnaawan?",
        "assistant": "وعلیکم السلام! کٲشُر چھےٚ سٲنۍ مٲج زَبان تہٕ تَہذیٖبُک بُنیاد۔ اگر تُہۍ رومن کٲشُر منٛز تہِ لیکھِو، بہٕ ہیٚکہٕ سَمجِھتھ تہٕ کٲشُر یا رومن منٛز جَواب دِتھ۔ تُہۍ کِیا سؠکھُن یا تَرجَمہٕ کَرُن یَژھان چھِو؟",
    },
    {
        "user": "Translate to Kashmiri: I love reading Kashmiri books in the morning.",
        "assistant": "مےٚ چھُ صُبحَس کٲشِرؠ کِتابہٕ پَرُن سؠٹھاہ پَسَنٛد۔",
    },
    {
        "user": "یَتھ جُملَس کَرِو اَنٛگریٖزی منٛز تَرجَمہٕ: عِلم چھُ سارِوٕے کھۄتہٕ بٔڑ دَولَتھ۔",
        "assistant": "Knowledge is the greatest wealth of all.",
    },
]


CF_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u061c\u00ad]")


def normalize_text(value: object) -> str:
    text = unicodedata.normalize("NFC", str(value or ""))
    text = CF_RE.sub("", text).translate(VARIANTS)
    text = re.sub(r"\s+", " ", text).strip()
    return unicodedata.normalize("NFC", text)


def dedup_fingerprint(text: str) -> str:
    norm = re.sub(r"\s+", " ", normalize_text(text)).casefold()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def arabic_letter_share(text: str) -> float:
    letters = LETTER_RE.findall(text)
    if not letters:
        return 0.0
    return len(ARABIC_RE.findall(text)) / len(letters)


def is_clean_kashmiri_text(text: str, min_words: int = 2, max_words: int = 400, min_arabic_share: float = 0.65) -> bool:
    if not text:
        return False
    if DEVANAGARI_RE.search(text) or MARKUP_RE.search(text):
        return False
    if "{" in text or "}" in text or "http://" in text.casefold() or "https://" in text.casefold():
        return False
    words = text.split()
    if not (min_words <= len(words) <= max_words):
        return False
    return arabic_letter_share(text) >= min_arabic_share


def is_clean_parallel_pair(src: str, tgt: str, require_ks_arabic: bool = True) -> bool:
    src, tgt = normalize_text(src), normalize_text(tgt)
    if not src or not tgt or src.casefold() == tgt.casefold():
        return False
    if MARKUP_RE.search(src) or MARKUP_RE.search(tgt) or "{" in src or "{" in tgt:
        return False
    if "http://" in src.casefold() or "https://" in src.casefold():
        return False
    if not (1 <= len(src.split()) <= 120 and 1 <= len(tgt.split()) <= 140):
        return False
    if require_ks_arabic and not is_clean_kashmiri_text(tgt, min_words=1, max_words=140, min_arabic_share=0.55):
        return False
    return True


def format_chat_record(
    user_prompt: str,
    assistant_reply: str,
    task: str,
    source: str,
    system_prompt: str = KASHMIRI_SYSTEM_PROMPT,
) -> dict[str, Any]:
    return {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": normalize_text(user_prompt)},
            {"role": "assistant", "content": normalize_text(assistant_reply)},
        ],
        "task": task,
        "source": source,
    }


def load_heldout_fingerprints(data_dir: Path) -> tuple[set[str], list[dict[str, Any]]]:
    """Collect fingerprints from all held-out evaluation files so they never leak into training."""
    blocked: set[str] = set()
    eval_items: list[dict[str, Any]] = []

    opus_eval = data_dir / "opus-en-ks" / "evaluation-silver.jsonl"
    if opus_eval.is_file():
        for line in opus_eval.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            en, ks = normalize_text(row.get("english")), normalize_text(row.get("kashmiri"))
            if en and ks:
                blocked.add(dedup_fingerprint(en))
                blocked.add(dedup_fingerprint(ks))
                eval_items.append({"split": "opus_eval", "english": en, "kashmiri": ks})

    ud_eval = data_dir / "ud-kashmiri-zaan" / "evaluation.jsonl"
    if ud_eval.is_file():
        for line in ud_eval.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            en, ks = normalize_text(row.get("english")), normalize_text(row.get("kashmiri"))
            if en and ks:
                blocked.add(dedup_fingerprint(en))
                blocked.add(dedup_fingerprint(ks))
                eval_items.append({"split": "ud_zaan_eval", "english": en, "kashmiri": ks})

    heldout_grammar = data_dir / "user-reviewed-heldout-grammar.json"
    if heldout_grammar.is_file():
        obj = json.loads(heldout_grammar.read_text(encoding="utf-8"))
        for rec in obj.get("records", []):
            en = normalize_text(rec.get("english"))
            ks = normalize_text(rec.get("kashmiri"))
            if en:
                blocked.add(dedup_fingerprint(en))
            if ks:
                blocked.add(dedup_fingerprint(ks))
            if en and ks:
                eval_items.append({"split": "heldout_grammar", "english": en, "kashmiri": ks})

    return blocked, eval_items


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def collect_local_corpora(
    data_dir: Path,
    blocked_fps: set[str],
    gold_upsample: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Load Cipher's local gold/silver parallel, grammar, and monolingual datasets."""
    cpt_docs: list[dict[str, Any]] = []
    sft_rows: list[dict[str, Any]] = []
    stats: Counter[str] = Counter()
    seen_cpt: set[str] = set()
    seen_sft: set[str] = set()

    def add_cpt(text: str, source: str, lang: str = "ks") -> None:
        t = normalize_text(text)
        fp = dedup_fingerprint(t)
        if not t or fp in blocked_fps or fp in seen_cpt:
            return
        if lang == "ks" and not is_clean_kashmiri_text(t, min_words=4, max_words=800):
            return
        seen_cpt.add(fp)
        cpt_docs.append({"text": t, "source": source, "lang": lang})
        stats[f"cpt:{source}"] += 1

    def add_sft(user_p: str, assistant_r: str, task: str, source: str, repeat: int = 1) -> None:
        u, a = normalize_text(user_p), normalize_text(assistant_r)
        if not u or not a:
            return
        if dedup_fingerprint(u) in blocked_fps or dedup_fingerprint(a) in blocked_fps:
            return
        pair_fp = dedup_fingerprint(f"{u}\0{a}")
        if pair_fp in seen_sft:
            return
        seen_sft.add(pair_fp)
        row = format_chat_record(u, a, task=task, source=source)
        for _ in range(max(1, repeat)):
            sft_rows.append(row)
        stats[f"sft:{source}"] += 1

    # 1. Seed conversational examples (oversampled slightly for persona stability)
    for item in CHAT_SEED_CONVERSATIONS:
        add_sft(item["user"], item["assistant"], task="chat_seed", source="cipher_chat_seed", repeat=2)

    # 2. Gold English <-> Kashmiri pairs (oversampled)
    gold_sources = [
        ("approved_parallel", _load_jsonl(data_dir / "approved-parallel.jsonl")),
        ("combined_parallel", [
            r for r in _load_jsonl(data_dir / "combined-parallel.jsonl")
            if str(r.get("status", "")).lower() in ("approved", "owner-approved", "reviewed", "")
        ]),
        ("opus_approved", [
            r for r in _load_jsonl(data_dir / "opus-sentence-review" / "approved-pairs.jsonl")
            if r.get("trainingEligible", True)
        ]),
        ("reusable_reviewed", _load_jsonl(data_dir / "reusable-language-memory" / "reviewed-pairs.jsonl")),
    ]
    for src_name, rows in gold_sources:
        for row in rows:
            en = normalize_text(row.get("english"))
            ks = normalize_text(row.get("kashmiri"))
            if not is_clean_parallel_pair(en, ks, require_ks_arabic=True):
                continue
            add_cpt(ks, source=src_name, lang="ks")
            add_sft(
                f"Translate this English sentence into natural Perso-Arabic Kashmiri:\n{en}",
                ks,
                task="en_to_ks",
                source=src_name,
                repeat=gold_upsample,
            )
            add_sft(
                f"یَتھ کٲشِرِس جُملَس کَرِو اَنٛگریٖزی منٛز تَرجَمہٕ:\n{ks}",
                en,
                task="ks_to_en",
                source=src_name,
                repeat=max(1, gold_upsample - 1),
            )
            translit = normalize_text(row.get("transliteration"))
            if translit and len(translit.split()) >= 2:
                add_sft(
                    f"Convert this Roman Kashmiri sentence into Perso-Arabic Kashmiri:\n{translit}",
                    ks,
                    task="roman_to_ks",
                    source=src_name,
                    repeat=1,
                )

    # 3. Native-speaker grammar lessons (Perso-Arabic + Roman examples)
    for lesson_path in sorted(data_dir.glob("native-speaker-grammar-lesson-*.json")):
        obj = json.loads(lesson_path.read_text(encoding="utf-8"))
        for ex in obj.get("ownerExamples", []):
            en = normalize_text(ex.get("english"))
            ks = normalize_text(ex.get("kashmiri"))
            if not en or not ks:
                continue
            is_arab = arabic_letter_share(ks) >= 0.55
            if is_arab and is_clean_parallel_pair(en, ks, require_ks_arabic=True):
                add_sft(
                    f"Translate into natural Kashmiri:\n{en}",
                    ks,
                    task="grammar_lesson_en_ks",
                    source="native_grammar_lessons",
                    repeat=gold_upsample,
                )
            elif not is_arab and is_clean_parallel_pair(en, ks, require_ks_arabic=False):
                add_sft(
                    f"Translate into Roman Kashmiri:\n{en}",
                    ks,
                    task="grammar_lesson_roman",
                    source="native_grammar_lessons",
                    repeat=2,
                )

    # 4. OPUS clean silver English <-> Kashmiri
    for row in _load_jsonl(data_dir / "opus-en-ks" / "train-silver.jsonl"):
        en = normalize_text(row.get("english"))
        ks = normalize_text(row.get("kashmiri"))
        if is_clean_parallel_pair(en, ks, require_ks_arabic=True):
            add_cpt(ks, source="opus_silver", lang="ks")
            add_sft(
                f"Translate into Kashmiri:\n{en}",
                ks,
                task="en_to_ks",
                source="opus_silver",
                repeat=1,
            )

    # 5. CoRIL Hindi -> Kashmiri (CC BY 4.0)
    coril_path = data_dir / "coril" / "train.tsv"
    if coril_path.is_file():
        for line in coril_path.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            hi, ks = normalize_text(parts[0]), normalize_text(parts[1])
            if is_clean_parallel_pair(hi, ks, require_ks_arabic=True):
                add_cpt(ks, source="coril_ks", lang="ks")
                add_sft(
                    f"اَتھ ہِنٛدی جُملَس کَرِو کٲشُر منٛز تَرجَمہٕ:\n{hi}",
                    ks,
                    task="hi_to_ks",
                    source="coril_hi_ks",
                    repeat=1,
                )

    # 6. Local Kashmiri Wikipedia & Pali-Wiki monolingual + Q&A / summarization
    for row in _load_jsonl(data_dir / "indic-wikipedia-kashmiri" / "articles.jsonl"):
        title = normalize_text(row.get("title"))
        text = normalize_text(row.get("text"))
        if not is_clean_kashmiri_text(text, min_words=20, max_words=1500):
            continue
        add_cpt(f"{title}\n{text}" if title else text, source="local_wiki_ks", lang="ks")
        if title and len(text.split()) >= 35:
            sentences = [s.strip() for s in re.split(r"[۔.!؟\n]+", text) if len(s.strip().split()) >= 5]
            if sentences:
                lead = "۔ ".join(sentences[:2]) + "۔"
                add_sft(
                    f"«{title}» مُتعلِق دیِو کٲشُر منٛز مُختَصَر تَعارُف:",
                    lead,
                    task="wiki_qa_ks",
                    source="local_wiki_qa",
                    repeat=1,
                )

    for row in _load_jsonl(data_dir / "pali-wiki-monolingual.jsonl"):
        text = normalize_text(row.get("text"))
        add_cpt(text, source="pali_wiki_ks", lang="ks")

    return cpt_docs, sft_rows, dict(stats)


def append_hf_corpora(
    cpt_docs: list[dict[str, Any]],
    sft_rows: list[dict[str, Any]],
    eval_items: list[dict[str, Any]],
    blocked_fps: set[str],
    max_cpt_hf_docs: int = 80_000,
    max_bpcc_pairs: int = 35_000,
    max_english_replay: int = 12_000,
) -> dict[str, int]:
    """Stream ungated & token-authorized Kashmiri + replay datasets from Hugging Face."""
    from datasets import load_dataset
    from huggingface_hub import hf_hub_download

    hf_stats: Counter[str] = Counter()
    seen_cpt = {dedup_fingerprint(d["text"]) for d in cpt_docs}

    def try_add_cpt(text: str, source: str, lang: str = "ks") -> bool:
        t = normalize_text(text)
        fp = dedup_fingerprint(t)
        if not t or fp in blocked_fps or fp in seen_cpt:
            return False
        if lang == "ks" and not is_clean_kashmiri_text(t, min_words=5, max_words=1200):
            return False
        if lang == "en" and not (25 <= len(t.split()) <= 900):
            return False
        seen_cpt.add(fp)
        cpt_docs.append({"text": t, "source": source, "lang": lang})
        hf_stats[f"cpt:{source}"] += 1
        return True

    # 1. FLORES+ devtest (held-out benchmark ONLY — never trained on)
    try:
        eng_file = Path(hf_hub_download("openlanguagedata/flores_plus", "devtest/eng_Latn.jsonl", repo_type="dataset"))
        kas_file = Path(hf_hub_download("openlanguagedata/flores_plus", "devtest/kas_Arab.jsonl", repo_type="dataset"))
        eng_rows = [json.loads(l) for l in eng_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        kas_rows = [json.loads(l) for l in kas_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        for e_row, k_row in zip(eng_rows, kas_rows):
            en = normalize_text(e_row.get("text"))
            ks = normalize_text(k_row.get("text"))
            if en and ks:
                blocked_fps.add(dedup_fingerprint(en))
                blocked_fps.add(dedup_fingerprint(ks))
                eval_items.append({"split": "flores_plus_devtest", "english": en, "kashmiri": ks})
                hf_stats["eval:flores_plus_devtest"] += 1
    except Exception as exc:
        print(f"[warn] FLORES+ skipped: {exc}")

    # Also block FLORES+ dev split to prevent contamination
    try:
        for fname in ("dev/eng_Latn.jsonl", "dev/kas_Arab.jsonl"):
            p = Path(hf_hub_download("openlanguagedata/flores_plus", fname, repo_type="dataset"))
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    blocked_fps.add(dedup_fingerprint(json.loads(line).get("text", "")))
    except Exception:
        pass

    # 2. Kashmiri Wikipedia (20231101.ks) -> CPT + Kashmiri Q&A SFT
    try:
        ds_wiki = load_dataset("wikimedia/wikipedia", "20231101.ks", split="train", streaming=True)
        for row in ds_wiki:
            title = normalize_text(row.get("title"))
            text = normalize_text(row.get("text"))
            if try_add_cpt(f"{title}\n{text}" if title else text, "hf_wikipedia_ks", "ks"):
                if title and len(text.split()) >= 40:
                    sents = [s.strip() for s in re.split(r"[۔.!؟\n]+", text) if len(s.strip().split()) >= 6]
                    if sents:
                        sft_rows.append(
                            format_chat_record(
                                f"«{title}» کیا چھُ؟ کٲشُر منٛز وضاحَتھ کَرِو۔",
                                "۔ ".join(sents[:3]) + "۔",
                                task="wiki_qa_ks",
                                source="hf_wikipedia_qa",
                            )
                        )
                        hf_stats["sft:hf_wikipedia_qa"] += 1
    except Exception as exc:
        print(f"[warn] wikimedia/wikipedia ks skipped: {exc}")

    # 3. Sangraha verified/kas + IndicCorpV2 kas_Arab + FineWeb-2 kas_Arab -> CPT
    cpt_streams = [
        ("ai4bharat/sangraha", "verified", "kas", "hf_sangraha_kas", max_cpt_hf_docs // 2),
        ("ai4bharat/IndicCorpV2", "indiccorp_v2", "kas_Arab", "hf_indiccorp_kas", max_cpt_hf_docs // 3),
        ("HuggingFaceFW/fineweb-2", "kas_Arab", "train", "hf_fineweb2_kas", max_cpt_hf_docs // 6),
    ]
    for ds_id, cfg, split_name, tag, cap in cpt_streams:
        try:
            stream = load_dataset(ds_id, cfg, split=split_name, streaming=True)
            added = 0
            for row in stream:
                if added >= cap:
                    break
                if try_add_cpt(row.get("text", ""), tag, "ks"):
                    added += 1
        except Exception as exc:
            print(f"[warn] {ds_id} ({cfg}/{split_name}) skipped: {exc}")

    # 4. GAASH-Lab/Bolbosh transcripts (train + validation only, never test)
    for split_name in ("train", "validation"):
        try:
            ds_b = load_dataset("GAASH-Lab/Bolbosh", split=split_name, streaming=True)
            for row in ds_b:
                try_add_cpt(row.get("text", ""), f"hf_bolbosh_{split_name}", "ks")
        except Exception as exc:
            print(f"[warn] GAASH-Lab/Bolbosh {split_name} skipped: {exc}")

    # 5. ai4bharat/BPCC (eng_Latn <-> kas_Arab) -> SFT translation
    bpcc_added = 0
    for tsv_name in ("bpcc-seed-latest/kas_Arab.tsv", "daily/kas_Arab.tsv"):
        if bpcc_added >= max_bpcc_pairs:
            break
        try:
            p = Path(hf_hub_download("ai4bharat/BPCC", tsv_name, repo_type="dataset"))
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                if bpcc_added >= max_bpcc_pairs:
                    break
                cols = line.split("\t")
                if len(cols) < 2:
                    continue
                # BPCC TSV typically has src_lang, tgt_lang, src, tgt OR eng, kas
                en_cand, ks_cand = (cols[-2], cols[-1]) if len(cols) >= 2 else ("", "")
                if ARABIC_RE.search(en_cand) and not ARABIC_RE.search(ks_cand):
                    en_cand, ks_cand = ks_cand, en_cand
                en, ks = normalize_text(en_cand), normalize_text(ks_cand)
                if not is_clean_parallel_pair(en, ks, require_ks_arabic=True):
                    continue
                if dedup_fingerprint(en) in blocked_fps or dedup_fingerprint(ks) in blocked_fps:
                    continue
                sft_rows.append(
                    format_chat_record(
                        f"Translate into Kashmiri:\n{en}",
                        ks,
                        task="en_to_ks",
                        source="hf_bpcc",
                    )
                )
                if bpcc_added % 2 == 0:
                    sft_rows.append(
                        format_chat_record(
                            f"Translate this Kashmiri sentence into English:\n{ks}",
                            en,
                            task="ks_to_en",
                            source="hf_bpcc",
                        )
                    )
                bpcc_added += 1
                hf_stats["sft:hf_bpcc"] += 1
        except Exception as exc:
            print(f"[warn] BPCC {tsv_name} skipped: {exc}")

    # 6. English replay for CPT & SFT (prevents catastrophic forgetting)
    try:
        ds_en_wiki = load_dataset("wikimedia/wikipedia", "20231101.en", split="train", streaming=True)
        en_cpt = 0
        for row in ds_en_wiki:
            if en_cpt >= max(2000, max_english_replay // 2):
                break
            if try_add_cpt(row.get("text", "")[:2500], "hf_en_replay", "en"):
                en_cpt += 1
    except Exception as exc:
        print(f"[warn] English CPT replay skipped: {exc}")

    try:
        ds_alpaca = load_dataset("yahma/alpaca-cleaned", split="train", streaming=True)
        en_sft = 0
        for row in ds_alpaca:
            if en_sft >= max_english_replay:
                break
            inst = normalize_text(row.get("instruction"))
            inp = normalize_text(row.get("input"))
            out = normalize_text(row.get("output"))
            if not inst or not out:
                continue
            prompt = f"{inst}\n\n{inp}" if inp else inst
            sft_rows.append(format_chat_record(prompt, out, task="en_assistant_replay", source="hf_alpaca_replay"))
            en_sft += 1
            hf_stats["sft:hf_alpaca_replay"] += 1
    except Exception as exc:
        print(f"[warn] English SFT replay skipped: {exc}")

    return dict(hf_stats)


def prepare_all(args: argparse.Namespace) -> dict[str, Any]:
    out_dir = args.output.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)

    blocked_fps, eval_items = load_heldout_fingerprints(args.data_dir.resolve())
    cpt_docs, sft_rows, local_stats = collect_local_corpora(
        args.data_dir.resolve(),
        blocked_fps=blocked_fps,
        gold_upsample=args.gold_upsample,
    )

    hf_stats: dict[str, int] = {}
    if args.include_hf:
        hf_stats = append_hf_corpora(
            cpt_docs=cpt_docs,
            sft_rows=sft_rows,
            eval_items=eval_items,
            blocked_fps=blocked_fps,
            max_cpt_hf_docs=args.max_cpt_hf_docs,
            max_bpcc_pairs=args.max_bpcc_pairs,
            max_english_replay=args.max_english_replay,
        )

    # Final leak-guard pass (in case FLORES+ added blocked hashes during append_hf_corpora)
    cpt_docs = [d for d in cpt_docs if dedup_fingerprint(d["text"]) not in blocked_fps]
    sft_rows = [
        r for r in sft_rows
        if dedup_fingerprint(r["messages"][1]["content"]) not in blocked_fps
        and dedup_fingerprint(r["messages"][2]["content"]) not in blocked_fps
    ]

    rng.shuffle(cpt_docs)
    rng.shuffle(sft_rows)

    cpt_val_n = min(max(20, int(len(cpt_docs) * 0.02)), 400) if len(cpt_docs) > 100 else max(1, len(cpt_docs) // 10)
    sft_val_n = min(max(20, int(len(sft_rows) * 0.02)), 400) if len(sft_rows) > 100 else max(1, len(sft_rows) // 10)

    def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
        path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""),
            encoding="utf-8",
        )

    write_jsonl(out_dir / "cpt_val.jsonl", cpt_docs[:cpt_val_n])
    write_jsonl(out_dir / "cpt_train.jsonl", cpt_docs[cpt_val_n:])
    write_jsonl(out_dir / "sft_val.jsonl", sft_rows[:sft_val_n])
    write_jsonl(out_dir / "sft_train.jsonl", sft_rows[sft_val_n:])
    write_jsonl(out_dir / "eval_benchmark.jsonl", eval_items)

    report = {
        "includeHf": args.include_hf,
        "heldoutFingerprintsBlocked": len(blocked_fps),
        "cptTrainCount": max(0, len(cpt_docs) - cpt_val_n),
        "cptValCount": cpt_val_n if cpt_docs else 0,
        "sftTrainCount": max(0, len(sft_rows) - sft_val_n),
        "sftValCount": sft_val_n if sft_rows else 0,
        "evalBenchmarkCount": len(eval_items),
        "localStats": local_stats,
        "hfStats": hf_stats,
    }
    (out_dir / "llm-data-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output", type=Path, default=Path("/content/koshur-llm-data"))
    parser.add_argument("--include-hf", action="store_true", help="Stream Hugging Face Kashmiri + replay corpora")
    parser.add_argument("--gold-upsample", type=int, default=3)
    parser.add_argument("--max-cpt-hf-docs", type=int, default=80_000)
    parser.add_argument("--max-bpcc-pairs", type=int, default=35_000)
    parser.add_argument("--max-english-replay", type=int, default=12_000)
    parser.add_argument("--seed", type=int, default=2603)
    prepare_all(parser.parse_args())


if __name__ == "__main__":
    main()
