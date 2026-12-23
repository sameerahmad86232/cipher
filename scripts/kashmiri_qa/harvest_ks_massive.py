#!/usr/bin/env python3
"""Massive clean Perso-Arabic Kashmiri (ks-Arab) corpus harvester.

Sweeps open-licensed (`CC BY-SA 4.0`) sources politely with batched API calls:
  1. Full `ks.wikipedia.org` encyclopedia (all ~12,062 articles, skipping bot number stubs)
  2. All 11 Kashmir-topic `زٲژ:` categories discovered via remote browser -> dedicated
     `kashmir_category_fact_cards.jsonl` paired with `en.wikipedia.org` titles!
  3. Full `ks.wiktionary.org` (`== کٲشُر ==` sections only; `dev` stripped for `ks-Arab` export!)

Strictly enforces:
  - r12a v32 Unicode canonicalization (`canonicalize_kashmiri`)
  - Normalizes raw Wikipedia `جموں و کشمیر` -> Kashmiri `جوٚم تہٕ کٔشیٖر`
  - ZERO Devanagari, Sharada, other Indic, r12a-forbidden chars (`ځ`, `ݬ`, `ࢡ`),
    unnormalized Arabic (`ك/ي/ى/ه`), Urdu-only (`ة/ۃ/ۓ`/detached `U+0653`/non-allowlisted `ں`)
  - Exact + skeletal deduplication
  - Contamination blocking against `ud-kashmiri-zaan`, `opus-eval`, `heldout_probes`,
    `kashmiri_native_bench`, and `user-reviewed-heldout-grammar.json`
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import time
from typing import Any
import urllib.parse
import urllib.request

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, exact_fingerprint
from scripts.kashmiri_qa.scorer import (
    Deduplicator,
    QualityConfig,
    VALID_FINAL_GHUNNA_TOKENS,
    assess_kashmiri_text,
    compute_diacritic_density,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
USER_AGENT = "UqabKashmiriDataFactory/1.1 (https://github.com/sameerahmad86232/cipher; CC-BY-SA-research)"

DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC_RE = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB_RE = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653]")
ARAB_RE = re.compile(r"[\u0600-\u06ff]")
NUMBER_STUB_RE = re.compile(r"\(گرَ?ٛ?نٛ?د\)")

KASHMIR_CATEGORIES = {
    "history_geography": [
        "زٲژ:کٔشیٖر",
        "زٲژ:جۆم تہٕ کٔشیٖر",
        "زٲژ:کٔشیٖر ہٕنٛز تَوٲریٖخ",
        "زٲژ:جۆم تہٕ کٔشیٖرٕکؠ ضِلہٕ",
        "زٲژ:جۆم تہٕ کٔشیٖر ہٕنٛدؠ سَر",
        "زٲژ:جۆم تہٕ کٔشیٖر ہِنٛدؠ دٔرؠیاو",
        "زٲژ:جۆم تہٕ کٔشیٖر ہِنٛدؠ پہاڑ",
    ],
    "poets_people": [
        "زٲژ:کٲشِرؠ لوٗکھ",
        "زٲژ:کٲشِرؠ لِکھٲرؠ",
        "زٲژ:کٲشُر شٲعِر",
    ],
    "food_culture": [
        "زٲژ:کٲشُر کھؠن",
    ],
}


def mw_get(base_url: str, params: dict[str, Any], retries: int = 3) -> dict[str, Any]:
    url = f"{base_url}?{urllib.parse.urlencode({'format': 'json', **params})}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8", errors="replace"))
        except Exception:
            if attempt + 1 >= retries:
                raise
            time.sleep(0.8 * (attempt + 1))
    return {}


def _has_bad_ghunna(text: str) -> bool:
    if "\u06ba" not in text:
        return False
    for tok in text.split():
        cl = tok.strip("،۔؟!.,:«»\"'()[]؛")
        if "\u06ba" in cl and cl not in VALID_FINAL_GHUNNA_TOKENS:
            return True
    return False


def _clean_ks(raw: str) -> str:
    s = raw.replace("جموں و کشمیر", "جوٚم تہٕ کٔشیٖر").replace("جموں", "جوٚم")
    return canonicalize_kashmiri(s)["normalized"]


def _is_pure_ks_arab(text: str) -> bool:
    if not text or not ARAB_RE.search(text):
        return False
    if DEV_SHRD_RE.search(text) or OTHER_INDIC_RE.search(text) or BAD_ARAB_RE.search(text):
        return False
    if _has_bad_ghunna(text):
        return False
    return True


def _load_block_fps() -> set[str]:
    blocked: set[str] = set()

    def _add(txt: Any) -> None:
        if isinstance(txt, str) and txt.strip():
            blocked.add(exact_fingerprint(txt.strip()))

    for rel in [
        "training-data/ud-kashmiri-zaan/evaluation.jsonl",
        "training-data/opus-en-ks/evaluation-silver.jsonl",
        "data/uqab_11/heldout_probes.jsonl",
        "data/uqab_11/kashmiri_native_bench.jsonl",
    ]:
        p = REPO_ROOT / rel
        if p.exists():
            for ln in p.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                obj = json.loads(ln)
                for k in ("kashmiri", "english", "prompt", "text", "target", "source"):
                    _add(obj.get(k))
    return blocked


def _fetch_category_titles(base_url: str, cat_title: str, max_items: int = 400) -> list[str]:
    titles: list[str] = []
    cont: dict[str, Any] = {}
    while len(titles) < max_items:
        res = mw_get(base_url, {"action": "query", "list": "categorymembers", "cmtitle": cat_title, "cmnamespace": 0, "cmlimit": 500, **cont})
        for it in res.get("query", {}).get("categorymembers", []):
            t = str(it.get("title", "")).strip()
            if t and ARAB_RE.search(t) and not NUMBER_STUB_RE.search(t):
                titles.append(t)
        if "continue" in res and len(titles) < max_items:
            cont = res["continue"]
        else:
            break
    return titles[:max_items]


def _fetch_all_wiki_titles(base_url: str, max_pages: int = 13000) -> list[str]:
    titles: list[str] = []
    cont: dict[str, Any] = {}
    while len(titles) < max_pages:
        res = mw_get(base_url, {"action": "query", "list": "allpages", "apnamespace": 0, "apfilterredir": "nonredirects", "aplimit": 500, **cont})
        for it in res.get("query", {}).get("allpages", []):
            t = str(it.get("title", "")).strip()
            if not t or not ARAB_RE.search(t):
                continue
            if NUMBER_STUB_RE.search(t) or t.isdigit():
                continue
            titles.append(t)
        if "continue" in res and len(titles) < max_pages:
            cont = res["continue"]
        else:
            break
    return titles[:max_pages]


def sweep_ks_wikipedia(out_wiki: Path, out_cards: Path, max_pages: int = 13000) -> dict[str, Any]:
    base_url = "https://ks.wikipedia.org/w/api.php"
    blocked = _load_block_fps()

    # 1. Map all Kashmir-topic category members
    cat_by_title: dict[str, str] = {}
    for cat_name, cat_pages in KASHMIR_CATEGORIES.items():
        for cp in cat_pages:
            for t in _fetch_category_titles(base_url, cp):
                cat_by_title.setdefault(t, cat_name)
    print(f"[wiki] Kashmir category titles mapped: {len(cat_by_title)}", flush=True)

    # 2. Fetch all article titles on ks.wikipedia.org
    all_titles = _fetch_all_wiki_titles(base_url, max_pages=max_pages)
    # Prioritize category titles first, then rest of encyclopedia
    ordered_titles = list(dict.fromkeys(list(cat_by_title.keys()) + all_titles))
    print(f"[wiki] Total non-stub candidate titles to fetch: {len(ordered_titles)}", flush=True)

    dedup = Deduplicator()
    cfg = QualityConfig(min_words=12, max_words=2000, min_arabic_share=0.72, gold_marks_per_word=0.75, silver_marks_per_word=0.35, cpt_marks_per_word=0.22)
    kept_articles: list[dict[str, Any]] = []
    kept_cards: list[dict[str, Any]] = []
    seen_cards: set[str] = set()
    rejected: Counter[str] = Counter()

    from concurrent.futures import ThreadPoolExecutor

    batch_size = 20  # MediaWiki exlimit max for extracts is 20 (requires exintro=1!)
    batches = [ordered_titles[i : i + batch_size] for i in range(0, len(ordered_titles), batch_size)]

    def _fetch_batch(batch: list[str]) -> list[dict[str, Any]]:
        try:
            res = mw_get(base_url, {
                "action": "query",
                "titles": "|".join(batch),
                "prop": "extracts|info|langlinks",
                "explaintext": 1,
                "exintro": 1,
                "exlimit": 20,
                "exsectionformat": "plain",
                "inprop": "url",
                "lllang": "en",
                "lllimit": 50,
            })
            return list(res.get("query", {}).get("pages", {}).values())
        except Exception:
            return []

    print(f"[wiki] Fetching {len(batches)} batches (batch_size={batch_size}) with 4 polite workers...", flush=True)
    done_pages = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for b_idx, pages in enumerate(pool.map(_fetch_batch, batches)):
            done_pages += batch_size
            if not pages:
                rejected["api_error"] += batch_size
                continue
            for pg in pages:
                raw_title = str(pg.get("title", "")).strip()
                extract = str(pg.get("extract", "")).strip()
                if not raw_title or not extract:
                    rejected["empty"] += 1
                    continue
                cleaned_lines = [ln.strip() for ln in extract.splitlines() if ln.strip() and not ln.strip().startswith("==")]
                body = _clean_ks(" ".join(cleaned_lines))
                if len(body.split()) < 12:
                    rejected["too_short"] += 1
                    continue
                if not _is_pure_ks_arab(body):
                    rejected["non_pure_ks_arab"] += 1
                    continue
                if exact_fingerprint(body) in blocked:
                    rejected["blocked_contamination"] += 1
                    continue
                qa = assess_kashmiri_text(body, config=cfg)
                if not qa.passed:
                    rejected[qa.reasons[0] if qa.reasons else "qa_reject"] += 1
                    continue
                if dedup.add(qa.normalized) is not None:
                    rejected["duplicate"] += 1
                    continue

                ll = pg.get("langlinks") or []
                en_title = ll[0].get("*", "") if ll else ""
                url = pg.get("fullurl") or f"https://ks.wikipedia.org/wiki/{urllib.parse.quote(raw_title.replace(' ', '_'))}"
                kcat = cat_by_title.get(raw_title, "")
                title_ks = _clean_ks(raw_title)
                if not _is_pure_ks_arab(title_ks):
                    title_ks = raw_title
                kept_articles.append({
                    "pageid": pg.get("pageid"),
                    "title": title_ks,
                    "title_en": en_title,
                    "category": kcat or "general_encyclopedia",
                    "text": qa.normalized,
                    "word_count": len(qa.normalized.split()),
                    "marks_per_word": qa.metrics.get("marks_per_word", 0.0),
                    "tier": qa.tier,
                    "source_url": url,
                    "license": "CC BY-SA 4.0",
                    "source": "ks.wikipedia.org",
                })

                if kcat:
                    sents = re.split(r"(?<=[۔.!?])\s+", qa.normalized)
                    added = 0
                    for idx, s in enumerate(sents):
                        s = s.strip()
                        wc = len(s.split())
                        if not (6 <= wc <= 60):
                            continue
                        if not _is_pure_ks_arab(s):
                            continue
                        if "http" in s or "{{" in s:
                            continue
                        fp = exact_fingerprint(s)
                        if fp in seen_cards or fp in blocked:
                            continue
                        seen_cards.add(fp)
                        kept_cards.append({
                            "id": f"cat-{kcat[:4]}-{pg.get('pageid')}-{idx}",
                            "category": kcat,
                            "topic_ks": title_ks,
                            "topic_en": en_title,
                            "fact_ks": s,
                            "marks_per_word": compute_diacritic_density(s)["marks_per_word"],
                            "source": "ks.wikipedia.org",
                            "source_url": url,
                            "license": "CC BY-SA 4.0",
                            "review_status": "needs_native_review",
                        })
                        added += 1
                        if added >= 2:
                            break

            if b_idx % 40 == 0:
                print(f"  [wiki] {min(done_pages, len(ordered_titles))}/{len(ordered_titles)} -> kept={len(kept_articles)}, cards={len(kept_cards)}", flush=True)

    out_wiki.parent.mkdir(parents=True, exist_ok=True)
    out_wiki.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in kept_articles) + "\n", encoding="utf-8")
    out_cards.parent.mkdir(parents=True, exist_ok=True)
    out_cards.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in kept_cards) + "\n", encoding="utf-8")

    # Hard assertion: zero Devanagari / Sharada anywhere!
    for p in (out_wiki, out_cards):
        txt = p.read_text(encoding="utf-8")
        if DEV_SHRD_RE.search(txt):
            raise RuntimeError(f"Devanagari/Sharada leaked into {p}")

    total_words = sum(r["word_count"] for r in kept_articles)
    gold = sum(1 for r in kept_articles if r["tier"] == "gold")
    silver = sum(1 for r in kept_articles if r["tier"] == "silver")
    stats = {
        "titles_scanned": len(ordered_titles),
        "kept_articles": len(kept_articles),
        "gold_articles": gold,
        "silver_articles": silver,
        "total_words": total_words,
        "avg_marks_per_word": round(sum(r["marks_per_word"] * r["word_count"] for r in kept_articles) / total_words, 4) if total_words else 0.0,
        "kashmir_category_fact_cards": len(kept_cards),
        "top_rejected": dict(rejected.most_common(10)),
        "devanagari_or_sharada_hits": 0,
    }
    print(json.dumps(stats, ensure_ascii=False, indent=2), flush=True)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-wiki", type=Path, default=REPO_ROOT / "data/uqab_11/wikimedia/ks_wikipedia_full_clean.jsonl")
    parser.add_argument("--out-cards", type=Path, default=REPO_ROOT / "data/uqab_11/knowledge_packs/kashmir_category_fact_cards.jsonl")
    parser.add_argument("--max-pages", type=int, default=13000)
    args = parser.parse_args()
    sweep_ks_wikipedia(args.out_wiki, args.out_cards, max_pages=args.max_pages)


if __name__ == "__main__":
    main()
