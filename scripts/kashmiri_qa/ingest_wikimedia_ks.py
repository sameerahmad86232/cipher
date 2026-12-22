#!/usr/bin/env python3
"""Fetch clean, CC BY-SA 4.0 Kashmiri lexicons, proverbs, and encyclopedia text
via official Wikimedia MediaWiki APIs, then filter through the r12a-aligned Quality Gate.

Sources:
  1. `en.wiktionary.org` — Category:Kashmiri_lemmas (2,150+ diacritized lemmas with
     English definitions, gender, transliteration, POS), proverbs, and phrases.
  2. `ks.wiktionary.org` — Kashmiri Wiktionary entries (up to `--max-ks-wikt`).
  3. `ks.wikipedia.org` — Clean plain-text extracts from Kashmiri Wikipedia
     (up to `--max-ks-wiki`, batched 20 pages/request, resumable).

All outputs go strictly under `data/uqab_11/wikimedia/` (never touches `uqab_10/`).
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

from scripts.kashmiri_qa.normalize import canonicalize_kashmiri
from scripts.kashmiri_qa.scorer import (
    Deduplicator,
    QualityConfig,
    assess_kashmiri_text,
    assess_lexicon_entry,
)

USER_AGENT = "cipher-uqab-kashmiri-qa/1.0 (https://github.com/sameerahmad86232/cipher; research corpus curation)"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / "data" / "uqab_11" / "wikimedia"

ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
DEV_RE = re.compile(r"[\u0900-\u097f]")
WIKI_REF_RE = re.compile(r"<ref[^>]*>.*?</ref>|<ref[^/>]*/?>", re.DOTALL | re.IGNORECASE)
WIKI_TEMPLATE_RE = re.compile(r"\{\{[^{}]*\}\}")
WIKI_LINK_PIPE_RE = re.compile(r"\[\[[^|\]]*\|([^\]]+)\]\]")
WIKI_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
WIKI_EXT_LINK_RE = re.compile(r"\[https?://\S+\s+([^\]]+)\]")
WIKI_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def mw_get(base_url: str, params: dict[str, Any], *, timeout: int = 20, retries: int = 3) -> dict[str, Any]:
    url = f"{base_url}?{urllib.parse.urlencode({'format': 'json', **params})}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception:
            if attempt + 1 >= retries:
                raise
            time.sleep(1.0 * (attempt + 1))
    return {}


def _clean_wikitext_gloss(raw: str) -> str:
    """Best-effort strip of Wiktionary markup from a `# ...` definition line."""
    s = WIKI_COMMENT_RE.sub("", raw)
    s = WIKI_REF_RE.sub("", s)
    # Extract common {{lb|ks|...}}, {{gloss|...}}, {{l|ks|...}}, {{m|ks|...}}
    s = re.sub(r"\{\{(?:lb|label|qualifier|q|context|cx)\|[^}]*\}\}", "", s)
    s = re.sub(r"\{\{(?:gloss|non-gloss definition|n-g)\|([^}|]+)[^}]*\}\}", r"\1", s)
    # Drop remaining simple templates iteratively
    for _ in range(3):
        nxt = WIKI_TEMPLATE_RE.sub("", s)
        if nxt == s:
            break
        s = nxt
    s = WIKI_LINK_PIPE_RE.sub(r"\1", s)
    s = WIKI_LINK_RE.sub(r"\1", s)
    s = WIKI_EXT_LINK_RE.sub(r"\1", s)
    s = re.sub(r"'{2,}", "", s)
    s = re.sub(r"\s+", " ", s).strip(" ;:,.-")
    return s


def _parse_ks_wikt_section(title: str, wikitext: str) -> dict[str, Any] | None:
    """Extract POS, gender, transliteration, and English glosses from an en.wiktionary `==Kashmiri==` section."""
    m = re.search(r"==\s*Kashmiri\s*==(.*?)(?:\n==[^=]|$)", wikitext, flags=re.DOTALL)
    if not m:
        return None
    sec = m.group(1)
    # Capture POS
    pos = ""
    pm = re.search(r"===\s*(Noun|Verb|Adjective|Adverb|Numeral|Pronoun|Proverb|Phrase|Interjection|Conjunction|Postposition|Particle|Proper noun)\s*===", sec)
    if pm:
        pos = pm.group(1)
    # Capture gender/transliteration from {{ks-noun|...}} or {{head|ks|...}}
    gender = ""
    gm = re.search(r"\{\{(?:ks-[a-z-]+|head\|ks)[^}]*\|g=([mf]+)", sec)
    if gm:
        gender = gm.group(1)
    tr = ""
    tm = re.search(r"\|tr=([^|}\n]+)", sec)
    if tm:
        tr = tm.group(1).strip()

    glosses: list[str] = []
    for line in sec.splitlines():
        if line.startswith("# ") and not line.startswith("#:") and not line.startswith("#*"):
            g = _clean_wikitext_gloss(line[2:])
            if g and len(g) >= 2 and "{" not in g:
                glosses.append(g)
        if len(glosses) >= 3:
            break
    if not glosses:
        return None
    return {
        "k": title.strip(),
        "e": "; ".join(glosses),
        "pos": pos,
        "gender": gender,
        "tr": tr,
    }


def fetch_en_wiktionary_kashmiri(out_dir: Path, *, max_pages: int = 2500) -> dict[str, Any]:
    base = "https://en.wiktionary.org/w/api.php"
    titles: list[str] = []
    for cat in ("Category:Kashmiri_lemmas", "Category:Kashmiri_proverbs", "Category:Kashmiri_phrases"):
        cont: dict[str, Any] = {}
        while len(titles) < max_pages:
            res = mw_get(base, {"action": "query", "list": "categorymembers", "cmtitle": cat, "cmtype": "page", "cmlimit": 500, **cont})
            for item in res.get("query", {}).get("categorymembers", []):
                t = str(item.get("title", "")).strip()
                if t and ARABIC_RE.search(t) and not DEV_RE.search(t) and t not in titles:
                    titles.append(t)
            if "continue" in res:
                cont = res["continue"]
            else:
                break

    titles = titles[:max_pages]
    print(f"[en.wiktionary] Collected {len(titles)} Perso-Arabic Kashmiri titles")

    kept: list[dict[str, Any]] = []
    rejected: Counter[str] = Counter()
    dedup = Deduplicator()

    batch_size = 40
    for i in range(0, len(titles), batch_size):
        batch = titles[i : i + batch_size]
        res = mw_get(base, {"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "titles": "|".join(batch)})
        pages = res.get("query", {}).get("pages", {})
        for pg in pages.values():
            title = str(pg.get("title", ""))
            revs = pg.get("revisions", [])
            if not revs:
                continue
            content = revs[0].get("slots", {}).get("main", {}).get("*", "")
            parsed = _parse_ks_wikt_section(title, content)
            if not parsed:
                rejected["no_gloss_parsed"] += 1
                continue
            qa = assess_lexicon_entry(parsed, require_diacritics=True)
            if not qa.passed:
                for r in qa.reasons:
                    rejected[r] += 1
                continue
            dup = dedup.add(f"{qa.normalized}\t{parsed['e']}")
            if dup is not None:
                rejected[f"dup_{dup}"] += 1
                continue
            kept.append({**parsed, "k": qa.normalized, "tier": qa.tier, "marks_per_word": qa.metrics.get("marks_per_word", 0), "source": "en.wiktionary.org (CC BY-SA 4.0)"})
        if (i // batch_size) % 10 == 0:
            print(f"  [en.wiktionary] processed {min(i + batch_size, len(titles))}/{len(titles)} -> kept={len(kept)}")
        time.sleep(0.1)

    out_path = out_dir / "en_wiktionary_kashmiri_clean.jsonl"
    out_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in kept) + ("\n" if kept else ""), encoding="utf-8")
    return {"titles_fetched": len(titles), "kept": len(kept), "rejected_reasons": dict(rejected.most_common(12)), "output": str(out_path)}


def fetch_ks_wikipedia_clean(out_dir: Path, *, max_articles: int = 3000) -> dict[str, Any]:
    base = "https://ks.wikipedia.org/w/api.php"
    titles: list[str] = []
    cont: dict[str, Any] = {}
    while len(titles) < max_articles:
        res = mw_get(base, {"action": "query", "list": "allpages", "apnamespace": 0, "apfrom": "آ", "apfilterredir": "nonredirects", "aplimit": 500, **cont})
        for item in res.get("query", {}).get("allpages", []):
            t = str(item.get("title", "")).strip()
            if not t or not ARABIC_RE.search(t) or DEV_RE.search(t):
                continue
            if "(گرَٛنٛد)" in t or "(گرنٛد)" in t or t.startswith("فہرست"):
                continue
            titles.append(t)
        if "continue" in res and len(titles) < max_articles:
            cont = res["continue"]
        else:
            break

    titles = titles[:max_articles]
    print(f"[ks.wikipedia] Fetching plain-text extracts for {len(titles)} articles (from 'آ', stubs filtered)")

    kept: list[dict[str, Any]] = []
    rejected: Counter[str] = Counter()
    tiers: Counter[str] = Counter()
    dedup = Deduplicator()
    cfg = QualityConfig(min_words=18, max_words=1200)

    batch_size = 20
    for i in range(0, len(titles), batch_size):
        batch = titles[i : i + batch_size]
        res = mw_get(base, {"action": "query", "prop": "extracts", "explaintext": 1, "exintro": 1, "exlimit": 20, "titles": "|".join(batch)})
        pages = res.get("query", {}).get("pages", {})
        for pg in pages.values():
            title = str(pg.get("title", "")).strip()
            extract = str(pg.get("extract", "")).strip()
            if not extract:
                rejected["empty_extract"] += 1
                continue
            if "چھُ اَکھ نَمبَر یُس" in extract or "کھۄتہٕ بوٚڈ چھُ تہٕ" in extract:
                rejected["number_stub_template"] += 1
                continue
            # Clean stray parenthetical non-Arabic glosses (e.g., Cyrillic/Greek/Devanagari names)
            extract_clean = re.sub(r"\([^)]*[\u0400-\u04ff\u0900-\u097f\u0370-\u03ff\u0980-\u0dff\u4e00-\u9fff\uac00-\ud7af][^)]*\)", "", extract)
            extract_clean = re.sub(r"\s+", " ", extract_clean).strip()
            qa = assess_kashmiri_text(extract_clean, config=cfg)
            if not qa.passed:
                for r in qa.reasons:
                    rejected[r] += 1
                continue
            dup = dedup.add(qa.normalized)
            if dup is not None:
                rejected[f"dup_{dup}"] += 1
                continue
            tiers[qa.tier] += 1
            kept.append(
                {
                    "title": canonicalize_kashmiri(title)["normalized"],
                    "text": qa.normalized,
                    "tier": qa.tier,
                    "marks_per_word": qa.metrics.get("marks_per_word", 0),
                    "word_count": qa.metrics.get("word_count", 0),
                    "source": "ks.wikipedia.org (CC BY-SA 4.0)",
                }
            )
        if (i // batch_size) % 15 == 0:
            print(f"  [ks.wikipedia] processed {min(i + batch_size, len(titles))}/{len(titles)} -> kept={len(kept)}")
        time.sleep(0.08)

    out_path = out_dir / "ks_wikipedia_clean.jsonl"
    out_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in kept) + ("\n" if kept else ""), encoding="utf-8")
    return {"articles_fetched": len(titles), "kept": len(kept), "tiers": dict(tiers), "rejected_reasons": dict(rejected.most_common(12)), "output": str(out_path)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--max-wikt-pages", type=int, default=2500)
    parser.add_argument("--max-wiki-articles", type=int, default=1200)
    parser.add_argument("--skip-wikt", action="store_true")
    parser.add_argument("--skip-wiki", action="store_true")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}
    if not args.skip_wikt:
        report["en_wiktionary"] = fetch_en_wiktionary_kashmiri(args.out_dir, max_pages=args.max_wikt_pages)
    if not args.skip_wiki:
        report["ks_wikipedia"] = fetch_ks_wikipedia_clean(args.out_dir, max_articles=args.max_wiki_articles)

    rp = args.out_dir / "wikimedia_ingest_report.json"
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
