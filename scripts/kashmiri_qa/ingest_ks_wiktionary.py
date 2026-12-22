#!/usr/bin/env python3
"""Sweep `ks.wiktionary.org` strictly extracting `== کٲشُر ==` (Kashmiri-only) entries.

Captures:
  - Diacritized Kashmiri headword
  - Kashmiri-in-Kashmiri definitions (`# ...`)
  - Proverbs (`=== دٔپِتھ ===`) and POS
  - Aligned Devanagari (`dv=...`) and IPA (`ipa=...`) when present in `{{ks-...}}` templates

Explicitly skips `== اُردوٗ ==` (Urdu) and other non-Kashmiri language sections!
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
from scripts.kashmiri_qa.scorer import Deduplicator, QualityConfig, assess_kashmiri_text

USER_AGENT = "cipher-uqab-kashmiri-qa/1.0 (https://github.com/sameerahmad86232/cipher)"
BASE_API = "https://ks.wiktionary.org/w/api.php"
ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
DEFAULT_OUT = Path(__file__).resolve().parents[2] / "data/uqab_11/wikimedia/ks_wiktionary_clean.jsonl"


def mw_get(params: dict[str, Any], *, retries: int = 3) -> dict[str, Any]:
    url = f"{BASE_API}?{urllib.parse.urlencode({'format': 'json', **params})}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8", errors="replace"))
        except Exception:
            if attempt + 1 >= retries:
                raise
            time.sleep(1.0 * (attempt + 1))
    return {}


def _clean_def(raw: str) -> str:
    s = re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)
    s = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", s)
    for _ in range(3):
        nxt = re.sub(r"\{\{[^{}]*\}\}", "", s)
        if nxt == s:
            break
        s = nxt
    s = re.sub(r"'{2,}", "", s)
    return re.sub(r"\s+", " ", s).strip(" ۔؛:,.-")


def parse_ks_section(title: str, wikitext: str) -> dict[str, Any] | None:
    """Extract strictly `== کٲشُر ==` section from ks.wiktionary wikitext."""
    m = re.search(r"==\s*کٲشُر\s*==(.*?)(?:\n==[^=]|$)", wikitext, flags=re.DOTALL)
    if not m:
        return None
    sec = m.group(1)
    # Extract aligned Devanagari and IPA from {{ks-...}} templates if present
    dv_m = re.search(r"\|dv=([^|}\n]+)", sec)
    ipa_m = re.search(r"\|ipa=([^|}\n]+)", sec)
    g_m = re.search(r"\|g=([mf]+)", sec)
    pos_m = re.search(r"===\s*(ناوُت|کَرُن|ؤنُت|صِفَتھ|دٔپِتھ|اَچھُر|ضمیر|فعل)\s*===", sec)

    defs: list[str] = []
    for ln in sec.splitlines():
        if ln.startswith("# ") and not ln.startswith("#:") and not ln.startswith("#*"):
            d = _clean_def(ln[2:])
            if d and ARABIC_RE.search(d):
                defs.append(d)
        if len(defs) >= 2:
            break
    if not defs and not dv_m:
        return None
    return {
        "k": title.strip(),
        "ks_def": "؛ ".join(defs),
        "dev": dv_m.group(1).strip() if dv_m else "",
        "ipa": ipa_m.group(1).strip() if ipa_m else "",
        "gender": g_m.group(1).strip() if g_m else "",
        "pos_ks": pos_m.group(1).strip() if pos_m else "",
        "is_proverb": "دٔپِتھ" in sec,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--max-pages", type=int, default=4600)
    args = parser.parse_args()

    titles: list[str] = []
    cont: dict[str, Any] = {}
    while len(titles) < args.max_pages:
        res = mw_get({"action": "query", "list": "allpages", "apnamespace": 0, "apfilterredir": "nonredirects", "aplimit": 500, **cont})
        for item in res.get("query", {}).get("allpages", []):
            t = str(item.get("title", "")).strip()
            if t and ARABIC_RE.search(t):
                titles.append(t)
        if "continue" in res and len(titles) < args.max_pages:
            cont = res["continue"]
        else:
            break
    titles = titles[: args.max_pages]
    print(f"[ks.wiktionary] Scanning {len(titles)} titles (strictly == کٲشُر == sections)")

    kept: list[dict[str, Any]] = []
    rejected: Counter[str] = Counter()
    dedup = Deduplicator()
    cfg = QualityConfig(min_words=1, max_words=20, min_arabic_share=0.80, gold_marks_per_word=0.75, silver_marks_per_word=0.35, cpt_marks_per_word=0.01)

    batch_size = 40
    for i in range(0, len(titles), batch_size):
        batch = titles[i : i + batch_size]
        res = mw_get({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "titles": "|".join(batch)})
        for pg in res.get("query", {}).get("pages", {}).values():
            title = str(pg.get("title", ""))
            revs = pg.get("revisions", [])
            if not revs:
                continue
            wikitext = revs[0].get("slots", {}).get("main", {}).get("*", "")
            parsed = parse_ks_section(title, wikitext)
            if not parsed:
                rejected["not_kashmiri_section"] += 1
                continue
            qa = assess_kashmiri_text(parsed["k"], config=cfg)
            if not qa.passed:
                for r in qa.reasons:
                    rejected[r] += 1
                continue
            if dedup.add(qa.normalized) is not None:
                rejected["dup"] += 1
                continue
            parsed["k"] = qa.normalized
            parsed["marks_per_word"] = qa.metrics.get("marks_per_word", 0)
            parsed["source"] = "ks.wiktionary.org (CC BY-SA 4.0)"
            kept.append(parsed)
        if (i // batch_size) % 20 == 0:
            print(f"  [ks.wiktionary] processed {min(i + batch_size, len(titles))}/{len(titles)} -> kept={len(kept)}")
        time.sleep(0.08)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in kept) + ("\n" if kept else ""), encoding="utf-8")
    proverbs = sum(1 for r in kept if r.get("is_proverb"))
    with_dev = sum(1 for r in kept if r.get("dev"))
    print(json.dumps({"titles_scanned": len(titles), "kept": len(kept), "proverbs": proverbs, "with_devanagari": with_dev, "top_rejected": dict(rejected.most_common(10)), "output": str(args.out)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
