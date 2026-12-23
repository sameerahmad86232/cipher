"""Harvest NEW open-licensed en.wiktionary.org usage examples/non-lemma forms & Tatoeba kas sentences."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
from typing import Any

UA = {"User-Agent": "uqab-expansion-round3/1.0 (https://github.com/sameerahmad86232/cipher)"}
ARABIC_RE = re.compile(r"[\u0620-\u06D5]")


def post_json(endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
    data = urllib.parse.urlencode(params).encode("utf-8")
    for attempt in range(4):
        try:
            req = urllib.request.Request(endpoint, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    return {}


def get_json(url: str) -> dict[str, Any]:
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    return {}


def extract_kashmiri_section(wikitext: str) -> str:
    # Split cleanly at top-level == Language == headings
    m = re.search(r"(?m)^==\s*Kashmiri\s*==\s*\r?\n", wikitext)
    if not m:
        return ""
    rest = wikitext[m.end():]
    m_end = re.search(r"(?m)^==[^=\s][^=]*==\s*$", rest)
    return rest[:m_end.start()] if m_end else rest


def clean_wiki_inline(s: str) -> str:
    s = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", s)
    s = s.replace("'''", "").replace("''", "")
    s = s.replace("\u200b", "").replace("\u200c", "")
    return re.sub(r"\s+", " ", s).strip()


def harvest_en_wiktionary_extra(out_path: str) -> None:
    cats = [
        "Category:Kashmiri_terms_with_usage_examples",
        "Category:Kashmiri_idioms_in_Arabic_script",
        "Category:Kashmiri_multiword_terms",
        "Category:Kashmiri_non-lemma_forms",
        "Category:Kashmiri_noun_forms_in_Arabic_script",
        "Category:Kashmiri_adjective_forms_in_Arabic_script",
        "Category:Kashmiri_verb_forms_in_Arabic_script",
        "Category:Kashmiri_proverbs",
        "Category:Kashmiri_phrases",
    ]
    pages: dict[str, set[str]] = {}
    for cat in cats:
        cont: dict[str, Any] = {}
        while True:
            params = {
                "action": "query",
                "list": "categorymembers",
                "cmtitle": cat,
                "cmnamespace": "0",
                "cmlimit": "500",
                "format": "json",
                "formatversion": "2",
                **cont,
            }
            d = post_json("https://en.wiktionary.org/w/api.php", params)
            for m in d.get("query", {}).get("categorymembers", []):
                title = m["title"]
                if ARABIC_RE.search(title):
                    pages.setdefault(title, set()).add(cat.replace("Category:", ""))
            if "continue" in d:
                cont = d["continue"]
            else:
                break
    print(f"en.wiktionary extra candidate Arabic-script pages: {len(pages)}")

    titles = sorted(pages.keys())
    usage_examples = 0
    forms = 0
    with open(out_path, "w", encoding="utf-8") as f:
        for i in range(0, len(titles), 25):
            batch = titles[i:i + 25]
            d = post_json("https://en.wiktionary.org/w/api.php", {
                "action": "query",
                "titles": "|".join(batch),
                "prop": "revisions",
                "rvprop": "content|ids",
                "rvslots": "main",
                "format": "json",
                "formatversion": "2",
            })
            for p in d.get("query", {}).get("pages", []):
                revs = p.get("revisions") or []
                if not revs:
                    continue
                content = revs[0].get("slots", {}).get("main", {}).get("content", "")
                revid = revs[0].get("revid", 0)
                sec = extract_kashmiri_section(content)
                if not sec:
                    continue
                enc = urllib.parse.quote(p["title"].replace(" ", "_"), safe="")
                url = f"https://en.wiktionary.org/wiki/{enc}?oldid={revid}#Kashmiri"

                # 1. {{ux|ks|...}}, {{usex|ks|...}}, {{uxi|ks|...}}
                for um in re.finditer(r"\{\{(?:ux|usex|uxi)\s*\|\s*ks\s*\|([^}]+)\}\}", sec):
                    args = [a.strip() for a in um.group(1).split("|")]
                    ks_txt = args[0]
                    en_txt = ""
                    for a in args[1:]:
                        if a.startswith("t=") or a.startswith("translation="):
                            en_txt = a.split("=", 1)[1].strip()
                        elif "=" not in a and not en_txt and re.search(r"[A-Za-z]", a):
                            en_txt = a
                    if en_txt and ARABIC_RE.search(ks_txt):
                        f.write(json.dumps({
                            "kind": "usage_example",
                            "headword": p["title"],
                            "kashmiri": clean_wiki_inline(ks_txt),
                            "english": clean_wiki_inline(en_txt),
                            "categories": sorted(pages[p["title"]]),
                            "source_url": url,
                            "source": "en.wiktionary.org:usage_examples",
                            "license": "CC BY-SA 4.0",
                        }, ensure_ascii=False) + "\n")
                        usage_examples += 1

                # 2. Non-lemma / multiword / idiom / proverb glosses
                tag_set = pages[p["title"]]
                if any(k in t.lower() for t in tag_set for k in ("form", "multiword", "idiom", "proverb", "phrase")):
                    defs = re.findall(r"(?m)^#\s+(.+)$", sec)
                    clean_defs = []
                    for df in defs[:4]:
                        if df.startswith(("#", ":", "*")):
                            continue
                        im = re.search(r"\{\{(?:inflection of|infl of)\s*\|\s*ks\s*\|([^|]+)\|[^|]*\|([^}]+)\}\}", df)
                        if im:
                            lemma = clean_wiki_inline(im.group(1))
                            tags = im.group(2).replace("|", " ").strip()
                            clean_defs.append(f"form of {lemma} ({tags})")
                        else:
                            # Handle {{lb|ks|...}} gloss
                            d2 = re.sub(r"\{\{(?:lb|label|ng|non-gloss|qualifier|q|gloss)\s*\|[^}]+\}\}", "", df)
                            d2 = re.sub(r"\{\{[^}]+\}\}", "", d2)
                            d2 = clean_wiki_inline(d2).strip(" ;,.")
                            if d2 and re.search(r"[A-Za-z]", d2):
                                clean_defs.append(d2)
                    if clean_defs:
                        f.write(json.dumps({
                            "kind": "lex_form",
                            "headword": p["title"],
                            "kashmiri": p["title"],
                            "english": "; ".join(clean_defs[:3]),
                            "categories": sorted(tag_set),
                            "source_url": url,
                            "source": "en.wiktionary.org:non_lemma_and_forms",
                            "license": "CC BY-SA 4.0",
                        }, ensure_ascii=False) + "\n")
                        forms += 1
            time.sleep(0.15)
    print(f"DONE en.wiktionary extra: {usage_examples} usage examples, {forms} form/multiword/idiom entries -> {out_path}")


def harvest_tatoeba_kas(out_path: str) -> None:
    page = 1
    total = 0
    arab = 0
    with open(out_path, "w", encoding="utf-8") as f:
        while page <= 40:
            url = f"https://tatoeba.org/eng/api_v0/search?from=kas&to=eng&orphans=no&unapproved=no&page={page}"
            d = get_json(url)
            results = d.get("results") or []
            if not results:
                break
            for r in results:
                ks = (r.get("text") or "").strip()
                sid = r.get("id")
                en_list = []
                for tr_group in (r.get("translations") or []):
                    for tr in tr_group:
                        if tr.get("lang") == "eng" and tr.get("text"):
                            en_list.append(tr["text"].strip())
                if ARABIC_RE.search(ks):
                    arab += 1
                f.write(json.dumps({
                    "id": sid,
                    "kashmiri": ks,
                    "english": en_list[0] if en_list else "",
                    "source_url": f"https://tatoeba.org/en/sentences/show/{sid}",
                    "source": "tatoeba.org:kas",
                    "license": "CC-BY 2.0 FR",
                }, ensure_ascii=False) + "\n")
                total += 1
            paging = d.get("paging", {}).get("Sentences", {})
            if not paging.get("nextPage"):
                break
            page += 1
            time.sleep(0.2)
    print(f"DONE Tatoeba kas: {total} total rows ({arab} Arabic-script) -> {out_path}")


if __name__ == "__main__":
    os.makedirs("/home/antigravity/scratch/raw", exist_ok=True)
    harvest_en_wiktionary_extra("/home/antigravity/scratch/raw/en_wiktionary_extra.jsonl")
    harvest_tatoeba_kas("/home/antigravity/scratch/raw/tatoeba_kas.jsonl")
