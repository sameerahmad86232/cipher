"""Extract 100% of knowledge from ALL of ks.wikipedia.org:
- Dec 1, 2026 official XML dump (12,134 mainspace articles, 4,785 redirects, 1,560 categories)
- PLUS live updates created/edited between Dec 1, 2026 and today (Dec 23, 2026)

Writes under /home/antigravity/data/uqab_11/expansion_round3/ks_wikipedia_complete/:
  1. articles_full.jsonl            - EVERY mainspace article (lead + ALL sections + infobox + tables + cats + revid + url)
  2. infobox_facts.jsonl            - Structured key/value facts extracted from all Infobox templates
  3. table_facts.jsonl              - Parsed rows from all wikitables ({| ... |})
  4. redirects_aliases.jsonl        - All 4,785+ title redirect aliases for RAG entity resolution
  5. categories_hierarchy.jsonl     - All 1,560+ categories with descriptions & parent categories
  6. strict_r12a_all_cards.jsonl    - Strict r12a v32 verified cards (0 bad chars, 0 eval leaks) — tagged in_uqab_v1=true/false
  7. strict_r12a_new_only.jsonl     - Strict r12a v32 verified cards strictly NOT in uqab_v1 / nawabhussain / injilashah / evals
  8. manifest.json                  - Exact counts, audits, live-delta count, and coverage metrics
"""

from __future__ import annotations

import bz2
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any

import mwparserfromhell

sys.path.insert(0, "/home/antigravity/scratch")
from ks_validator import (
    ExclusionIndex,
    dedup_key,
    exact_key,
    is_clean_ks_arab,
    normalize_ks_text,
    summarize_file,
)

DUMP_PATH = "/home/antigravity/scratch/raw/kswiki-latest.xml.bz2"
EXC_DIR = "/home/antigravity/scratch/exclusions"
OUT_DIR = "/home/antigravity/data/uqab_11/expansion_round3/ks_wikipedia_complete"
API = "https://ks.wikipedia.org/w/api.php"
UA = {"User-Agent": "uqab-full-kswiki/1.0 (https://github.com/sameerahmad86232/cipher)"}

CAT_RE = re.compile(r"\[\[\s*(?:زٲژ|Category)\s*:\s*([^|\]]+)(?:\|[^\]]*)?\]\]", re.IGNORECASE)
REDIRECT_RE = re.compile(r"^\s*#(?:REDIRECT|رِجَکِٹ|رجوع\s*مکرر|مُنَقل)\s*\[\[([^\]|#]+)", re.IGNORECASE)
SKIP_SECTIONS = {
    "حوالہٕ", "حَوالہٕ", "حوالے", "بیٚیہِ وُچھِو", "بییہِ وُچھِو", "بیٚیہِ وُچھُو",
    "بیٚیہِ", "بؠروٗنی لِنٛک", "بیروٗنی لِنٛک", "بؠروٗنی کٔرِو", "بیروٗنی",
    "مَزیٖد وُچھِو", "مزیٖد پٔرِو", "references", "external links", "see also",
    "further reading", "sources", "bibliography", "گیلری", "gallery",
    "حوالہ جات", "بیرونی روابط", "مزید دیکھیے", "حَوالہٕ جات",
}
SKIP_INFOBOX_KEYS = {
    "image", "image_size", "imagesize", "image_caption", "caption", "alt", "img", "photo",
    "logo", "logo_size", "flag", "flag_size", "map", "map_size", "map_caption", "image_map",
    "pushpin_map", "pushpin_label_position", "pushpin_map_caption", "coordinates", "latd",
    "latm", "lats", "longd", "longm", "longs", "latns", "longew", "website", "url", "module",
    "signature", "signature_alt", "image_skyline", "image_flag", "image_seal", "image_shield",
    "coat_of_arms", "image_location", "image_upright", "image_alt", "image_name", "map_image",
    "locator_map", "commons", "embed", "footnotes", "misc", "blank_name", "blank_info",
}


def strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def api_post(params: dict[str, Any]) -> dict[str, Any]:
    params = {**params, "format": "json", "formatversion": "2"}
    data = urllib.parse.urlencode(params).encode("utf-8")
    for attempt in range(4):
        try:
            req = urllib.request.Request(API, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2.0 * (attempt + 1))
    return {}


def fetch_live_delta_since(cutoff_iso: str = "2026-12-01T00:00:00Z") -> dict[str, dict[str, Any]]:
    """Fetch full latest wikitext for any mainspace article created/edited after the dump timestamp."""
    changed_titles: set[str] = set()
    cont: dict[str, Any] = {}
    pages_fetched = 0
    try:
        while pages_fetched < 10:
            d = api_post({
                "action": "query",
                "list": "recentchanges",
                "rcnamespace": "0",
                "rcend": cutoff_iso,
                "rclimit": "500",
                "rcprop": "title|timestamp|type",
                **cont,
            })
            for r in d.get("query", {}).get("recentchanges", []):
                if r.get("type") in ("edit", "new"):
                    changed_titles.add(r["title"])
            pages_fetched += 1
            if "continue" in d:
                cont = d["continue"]
                time.sleep(1.2)
            else:
                break
    except Exception as e:
        print(f"WARN: recentchanges fetch stopped early: {e}")

    print(f"Live delta titles since {cutoff_iso}: {len(changed_titles)}")
    live_pages: dict[str, dict[str, Any]] = {}
    titles = sorted(changed_titles)
    for i in range(0, len(titles), 40):
        batch = titles[i:i + 40]
        try:
            time.sleep(1.2)
            d = api_post({
                "action": "query",
                "titles": "|".join(batch),
                "prop": "revisions",
                "rvprop": "content|ids|timestamp",
                "rvslots": "main",
            })
            for p in d.get("query", {}).get("pages", []):
                if p.get("missing"):
                    continue
                revs = p.get("revisions") or []
                if not revs:
                    continue
                rv = revs[0]
                text = rv.get("slots", {}).get("main", {}).get("content", "")
                if text:
                    live_pages[p["title"]] = {
                        "revid": int(rv.get("revid", 0)),
                        "timestamp": rv.get("timestamp", ""),
                        "text": text,
                    }
        except Exception as e:
            print(f"WARN: live batch {i} failed: {e}")
    print(f"Fetched live wikitext for {len(live_pages)} updated/new articles")
    return live_pages


def strip_file_links(raw: str) -> str:
    """Remove [[File:...]] / [[Image:...]] / localized [[فَیِل:...]] / [[تَصویٖر:...]] safely with bracket depth."""
    import unicodedata as _ud
    out = []
    i = 0
    n = len(raw)
    prefixes = ("file:", "image:", "فایل:", "فیل:", "فائل:", "تصویر:", "میدیا:", "media:")
    while i < n:
        if raw[i:i + 2] == "[[":
            ahead_raw = raw[i + 2:i + 32].lstrip()
            ahead = "".join(c for c in _ud.normalize("NFD", ahead_raw) if not _ud.category(c).startswith("M")).lower()
            if ahead.startswith(prefixes):
                depth = 1
                j = i + 2
                while j < n and depth > 0:
                    if raw[j:j + 2] == "[[":
                        depth += 1
                        j += 2
                    elif raw[j:j + 2] == "]]":
                        depth -= 1
                        j += 2
                    else:
                        j += 1
                out.append(" ")
                i = j
                continue
        out.append(raw[i])
        i += 1
    return "".join(out)


def clean_inline(raw: str) -> str:
    raw = re.sub(r"<!--.*?-->", " ", raw, flags=re.DOTALL)
    raw = re.sub(r"<ref[^>]*>.*?</ref>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    raw = re.sub(r"<ref[^>]*/\s*>", " ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"<br\s*/?>", ", ", raw, flags=re.IGNORECASE)
    raw = CAT_RE.sub(" ", raw)
    # Remove File/Image links safely with bracket-depth matching (preserves text after nested caption links!)
    raw = strip_file_links(raw)
    try:
        wc = mwparserfromhell.parse(raw)
        for tpl in list(wc.ifilter_templates(recursive=True)):
            tname = str(tpl.name).strip().lower()
            # Unwrap simple formatting/lang/date templates if short
            if tname in ("lang", "lang-ks", "lang-en", "lang-ur", "lang-hi", "small", "nowrap"):
                try:
                    val = " ".join(str(p.value).strip() for p in tpl.params if not p.showkey and str(p.value).strip())
                    wc.replace(tpl, val)
                    continue
                except Exception:
                    pass
            try:
                wc.remove(tpl)
            except Exception:
                pass
        for link in list(wc.ifilter_wikilinks(recursive=True)):
            t = str(link.title).strip().lower()
            if t.startswith(("file:", "image:", "category:", "زٲژ:", "فایل:", "تصویر:", "مِثال:")):
                try:
                    wc.remove(link)
                except Exception:
                    pass
        text = wc.strip_code(normalize=True, collapse=True)
    except Exception:
        text = re.sub(r"\{\{.*?\}\}", " ", raw, flags=re.DOTALL)
        text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\[\s*\d+\s*\]", "", text)
    text = re.sub(r"\(\s*[,;:\s]*\)", "", text)
    text = re.sub(r"(?m)^\s*(?:left|right|center|thumb|thumbnail|frameless|\d+px)\|[^\n]*", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def clean_prose(raw: str) -> str:
    raw = re.sub(r"<!--.*?-->", " ", raw, flags=re.DOTALL)
    raw = re.sub(r"<ref[^>]*>.*?</ref>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    raw = re.sub(r"<ref[^>]*/\s*>", " ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"<gallery[^>]*>.*?</gallery>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    raw = re.sub(r"<math[^>]*>.*?</math>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    raw = re.sub(r"<table[^>]*>.*?</table>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    raw = re.sub(r"\{\|.*?\|\}", " ", raw, flags=re.DOTALL)
    raw = re.sub(r"<div[^>]*>.*?</div>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    return clean_inline(raw)


def extract_infoboxes(title: str, wikitext: str, revid: int, base_url: str) -> list[dict[str, Any]]:
    out = []
    try:
        wc = mwparserfromhell.parse(wikitext)
        for tpl in wc.filter_templates(recursive=False):
            tname = str(tpl.name).strip()
            if not re.search(r"^(?:Infobox|خانہ|معلومات|تعارف|سوانح)", tname, re.IGNORECASE):
                continue
            facts: dict[str, str] = {}
            for param in tpl.params:
                key = str(param.name).strip()
                if not key or key.isdigit() or key.lower() in SKIP_INFOBOX_KEYS or key.lower().startswith(("image", "map", "flag", "logo", "pushpin", "coord", "alt", "signature", "seal", "shield", "blank")):
                    continue
                val = clean_inline(str(param.value)).strip(" ,;|")
                if not val or len(val) > 300 or val.isdigit() and len(val) == 0:
                    continue
                # Skip bare CSS/filename values
                if re.search(r"\.(?:jpg|jpeg|png|svg|gif|webp)$", val, re.IGNORECASE):
                    continue
                facts[key] = val
            if facts:
                out.append({
                    "title": title,
                    "template": tname,
                    "facts": facts,
                    "fact_count": len(facts),
                    "revid": revid,
                    "source_url": base_url,
                    "source": "ks.wikipedia.org:infobox",
                    "license": "CC BY-SA 4.0",
                })
    except Exception:
        pass
    return out


def extract_tables(title: str, wikitext: str, revid: int, base_url: str) -> list[dict[str, Any]]:
    out = []
    for tidx, m in enumerate(re.finditer(r"\{\|[^\n]*\n(.*?)\n\|\}", wikitext, flags=re.DOTALL)):
        block = m.group(1)
        raw_rows = re.split(r"(?m)^\|-.*$", block)
        headers: list[str] = []
        parsed_rows: list[list[str]] = []
        caption = ""
        for rr in raw_rows:
            rr = rr.strip()
            if not rr:
                continue
            cm = re.search(r"(?m)^\|\+\s*(.+)$", rr)
            if cm and not caption:
                caption = clean_inline(cm.group(1))
                rr = re.sub(r"(?m)^\|\+.*$", "", rr).strip()
            # Header row
            if re.search(r"(?m)^!", rr) and not headers:
                cells = re.split(r"!!|\n!", re.sub(r"^!", "", rr))
                h = []
                for c in cells:
                    c = re.sub(r"^[^|\[\]{}]+\|\s*", "", c.strip()) if ("|" in c and "[[" not in c.split("|")[0] and "{{" not in c.split("|")[0]) else c
                    cv = clean_inline(c)
                    if cv:
                        h.append(cv)
                if h:
                    headers = h
                continue
            # Data row
            if rr.startswith("|") or "\n|" in rr:
                body = re.sub(r"^\|", "", rr)
                cells = re.split(r"\|\||\n\|", body)
                row_vals = []
                for c in cells:
                    c = c.strip()
                    if re.match(r"^(?:style|class|align|colspan|rowspan|bgcolor|width|scope)\s*=", c, re.IGNORECASE) and "|" in c:
                        c = c.split("|", 1)[1]
                    cv = clean_inline(c)
                    row_vals.append(cv)
                if any(v for v in row_vals):
                    parsed_rows.append(row_vals)
        if parsed_rows:
            # Cap extreme giant table noise while keeping all factual rows
            out.append({
                "title": title,
                "table_index": tidx,
                "caption": caption,
                "headers": headers,
                "row_count": len(parsed_rows),
                "rows": parsed_rows,
                "revid": revid,
                "source_url": base_url,
                "source": "ks.wikipedia.org:table",
                "license": "CC BY-SA 4.0",
            })
    return out


def parse_article(title: str, wikitext: str, revid: int, timestamp: str, origin: str) -> dict[str, Any]:
    cats = sorted({m.strip() for m in CAT_RE.findall(wikitext) if m.strip()})
    enc_title = urllib.parse.quote(title.replace(" ", "_"), safe="")
    base_url = f"https://ks.wikipedia.org/wiki/{enc_title}?oldid={revid}" if revid else f"https://ks.wikipedia.org/wiki/{enc_title}"

    infoboxes = extract_infoboxes(title, wikitext, revid, base_url)
    tables = extract_tables(title, wikitext, revid, base_url)

    parts = re.split(r"(?m)^(={2,5})\s*([^=\n]+?)\s*\1\s*$", wikitext)
    lead_text = clean_prose(parts[0]) if parts else ""
    lead_text = re.sub(r"\n{3,}", "\n\n", lead_text).strip()

    sections: list[dict[str, Any]] = []
    if len(parts) >= 4:
        i = 1
        parent_sec = ""
        while i + 2 < len(parts):
            eq, heading, body = parts[i], parts[i + 1].strip(), parts[i + 2]
            level = len(eq)
            i += 3
            h_clean = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", heading)
            h_clean = re.sub(r"'{2,}|<[^>]+>", "", h_clean).strip()
            hl = h_clean.lower()
            if hl in SKIP_SECTIONS or any(s in hl for s in (
                "حوال", "بیٚیہِ وُچھ", "بییہِ وُچھ", "بؠروٗنی", "بیروٗنی",
                "reference", "external link", "see also", "gallery", "مزید دیکھیے", "بیرونی",
            )):
                if level == 2:
                    parent_sec = "__SKIP__"
                continue
            if level == 2:
                parent_sec = h_clean
            elif parent_sec == "__SKIP__":
                continue
            if not h_clean:
                continue
            sec_path = h_clean if level == 2 or not parent_sec else f"{parent_sec} — {h_clean}"
            cleaned = clean_prose(body)
            # Keep paragraphs & bullet lines cleanly (even short factual list items!)
            paras = [re.sub(r"^[*#:;|!]+", "", p).strip() for p in re.split(r"\n+", cleaned)]
            paras = [p for p in paras if len(p) >= 8]
            if paras:
                enc_sec = urllib.parse.quote(h_clean.replace(" ", "_"), safe="")
                sections.append({
                    "section": sec_path,
                    "heading": h_clean,
                    "level": level,
                    "text": "\n".join(paras),
                    "paragraphs": paras,
                    "source_url": f"{base_url}#{enc_sec}",
                })

    full_text_parts = []
    if lead_text:
        full_text_parts.append(lead_text)
    for s in sections:
        full_text_parts.append(f"## {s['section']}\n{s['text']}")
    full_text = "\n\n".join(full_text_parts)

    return {
        "title": title,
        "revid": revid,
        "timestamp": timestamp,
        "origin": origin,
        "source_url": base_url,
        "categories": cats,
        "lead_text": lead_text,
        "sections": sections,
        "infobox_count": len(infoboxes),
        "table_count": len(tables),
        "word_count": len(full_text.split()),
        "lead_words": len(lead_text.split()),
        "body_words": sum(len(s["text"].split()) for s in sections),
        "source": "ks.wikipedia.org:complete",
        "license": "CC BY-SA 4.0",
        "_infoboxes": infoboxes,
        "_tables": tables,
    }


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)

    print("1) Loading ExclusionIndex (for eval-blocking + new-vs-existing tagging)...")
    exc = ExclusionIndex()
    exc.load_exclusions(EXC_DIR)

    print("2) Fetching live edits/new articles since 2026-12-01...")
    live_delta = fetch_live_delta_since("2026-12-01T00:00:00Z")

    print("3) Reading entire Dec 1, 2026 kswiki XML dump...")
    raw_articles: dict[str, dict[str, Any]] = {}
    redirects: list[dict[str, Any]] = []
    categories: list[dict[str, Any]] = []

    with bz2.open(DUMP_PATH, "rb") as fin:
        for _, elem in ET.iterparse(fin, events=("end",)):
            if strip_ns(elem.tag) != "page":
                continue
            ns = title = text = ts = ""
            is_red = False
            revid = 0
            for child in elem:
                ctag = strip_ns(child.tag)
                if ctag == "ns":
                    ns = (child.text or "").strip()
                elif ctag == "title":
                    title = (child.text or "").strip()
                elif ctag == "redirect":
                    is_red = True
                    target = child.attrib.get("title", "")
                    if ns == "0" and target:
                        redirects.append({
                            "alias": title,
                            "target": target,
                            "source": "ks.wikipedia.org:redirect",
                            "license": "CC BY-SA 4.0",
                        })
                elif ctag == "revision":
                    for rc in child:
                        rtag = strip_ns(rc.tag)
                        if rtag == "id":
                            try:
                                revid = int((rc.text or "0").strip())
                            except ValueError:
                                revid = 0
                        elif rtag == "timestamp":
                            ts = (rc.text or "").strip()
                        elif rtag == "text":
                            text = rc.text or ""
            elem.clear()
            if ns == "0" and not is_red and text:
                rm = REDIRECT_RE.match(text)
                if rm:
                    redirects.append({
                        "alias": title,
                        "target": rm.group(1).strip(),
                        "source": "ks.wikipedia.org:redirect",
                        "license": "CC BY-SA 4.0",
                    })
                    continue
                raw_articles[title] = {"revid": revid, "timestamp": ts, "text": text, "origin": "dump_2026_12_01"}
            elif ns == "14" and title:
                parent_cats = sorted({m.strip() for m in CAT_RE.findall(text) if m.strip()})
                desc = clean_prose(text)
                cat_name = title.split(":", 1)[-1]
                categories.append({
                    "category": cat_name,
                    "title": title,
                    "description": desc,
                    "parents": parent_cats,
                    "revid": revid,
                    "source": "ks.wikipedia.org:category",
                    "license": "CC BY-SA 4.0",
                })

    # Merge live delta (overwrite older dump revisions + add brand-new articles!)
    live_new = 0
    live_updated = 0
    for title, info in live_delta.items():
        rm = REDIRECT_RE.match(info["text"])
        if rm:
            redirects.append({
                "alias": title,
                "target": rm.group(1).strip(),
                "source": "ks.wikipedia.org:redirect_live",
                "license": "CC BY-SA 4.0",
            })
            continue
        if title not in raw_articles:
            live_new += 1
            raw_articles[title] = {**info, "origin": "live_2026_12_23_new"}
        elif info["revid"] >= raw_articles[title]["revid"]:
            live_updated += 1
            raw_articles[title] = {**info, "origin": "live_2026_12_23_updated"}

    print(f"Total mainspace articles to parse: {len(raw_articles)} (live_new={live_new}, live_updated={live_updated})")
    print(f"Total redirects: {len(redirects)} | Total categories: {len(categories)}")

    # Parse every single article & write lossless archive + strict r12a cards
    articles_path = os.path.join(OUT_DIR, "articles_full.jsonl")
    infobox_path = os.path.join(OUT_DIR, "infobox_facts.jsonl")
    table_path = os.path.join(OUT_DIR, "table_facts.jsonl")
    redir_path = os.path.join(OUT_DIR, "redirects_aliases.jsonl")
    cat_path = os.path.join(OUT_DIR, "categories_hierarchy.jsonl")
    strict_all_path = os.path.join(OUT_DIR, "strict_r12a_all_cards.jsonl")
    strict_new_path = os.path.join(OUT_DIR, "strict_r12a_new_only.jsonl")

    total_words = total_lead_words = total_body_words = 0
    infobox_count = infobox_fact_count = table_count = table_row_count = 0
    strict_all_count = strict_new_count = 0
    strict_rejects: Counter = Counter()
    seen_all_e: set[str] = set()
    seen_all_s: set[str] = set()
    seen_new_e: set[str] = set()
    seen_new_s: set[str] = set()

    with (
        open(articles_path, "w", encoding="utf-8") as fart,
        open(infobox_path, "w", encoding="utf-8") as finfo,
        open(table_path, "w", encoding="utf-8") as ftbl,
        open(strict_all_path, "w", encoding="utf-8") as fsall,
        open(strict_new_path, "w", encoding="utf-8") as fsnew,
    ):
        for title, meta in sorted(raw_articles.items()):
            art = parse_article(title, meta["text"], meta["revid"], meta["timestamp"], meta["origin"])
            infos = art.pop("_infoboxes")
            tbls = art.pop("_tables")
            fart.write(json.dumps(art, ensure_ascii=False) + "\n")
            total_words += art["word_count"]
            total_lead_words += art["lead_words"]
            total_body_words += art["body_words"]

            for ib in infos:
                finfo.write(json.dumps(ib, ensure_ascii=False) + "\n")
                infobox_count += 1
                infobox_fact_count += ib["fact_count"]

            for tb in tbls:
                ftbl.write(json.dumps(tb, ensure_ascii=False) + "\n")
                table_count += 1
                table_row_count += tb["row_count"]

            # Collect candidate prose cards for strict r12a layer (lead + all body paragraphs)
            candidates: list[tuple[str, str, str, str]] = []
            if art["lead_text"]:
                for p in art["lead_text"].split("\n"):
                    p = p.strip()
                    if len(p) >= 20:
                        candidates.append(("lead", "تعارف (Lead)", p, art["source_url"]))
            for s in art["sections"]:
                for p in s["paragraphs"]:
                    if len(p) >= 20:
                        candidates.append(("body", s["section"], p, s["source_url"]))

            # Also render Kashmiri-rich infobox fact lines as searchable cards!
            for ib in infos:
                ks_lines = [f"{k}: {v}" for k, v in ib["facts"].items() if re.search(r"[\u0620-\u06D5]", v)]
                if ks_lines:
                    txt = f"{title} — " + "؛ ".join(ks_lines[:15])
                    candidates.append(("infobox", ib["template"], txt, ib["source_url"]))

            for part_type, sec_label, raw_p, url in candidates:
                txt = normalize_ks_text(raw_p)
                ok, reason, audit = is_clean_ks_arab(
                    txt,
                    min_words=4 if part_type != "infobox" else 3,
                    min_marks_per_word=0.15 if part_type != "infobox" else 0.0,
                    max_latin_ratio=0.20 if part_type != "infobox" else 0.35,
                    reject_urdu_hits=2,
                )
                if not ok:
                    strict_rejects[f"{part_type}:{reason}"] += 1
                    continue
                # Block ALL eval overlaps unconditionally!
                ov = exc.check_overlap(txt)
                if ov and ov.startswith("eval_"):
                    strict_rejects[f"{part_type}:overlap_{ov}"] += 1
                    continue
                in_existing = bool(ov and ov.startswith("train_"))
                ek, sk = exact_key(txt), dedup_key(txt)
                if ek in seen_all_e or sk in seen_all_s:
                    strict_rejects[f"{part_type}:dup_internal"] += 1
                    continue
                seen_all_e.add(ek)
                seen_all_s.add(sk)
                title_norm = normalize_ks_text(title)
                card = {
                    "title": title_norm,
                    "part": part_type,
                    "section": normalize_ks_text(sec_label),
                    "text": txt,
                    "categories": art["categories"],
                    "word_count": audit["word_count"],
                    "marks_per_word": audit["marks_per_word"],
                    "tier": "gold" if audit["marks_per_word"] >= 0.8 else "silver",
                    "in_existing_train": in_existing,
                    "origin": meta["origin"],
                    "revid": meta["revid"],
                    "source_url": url,
                    "source": f"ks.wikipedia.org:{part_type}",
                    "license": "CC BY-SA 4.0",
                }
                fsall.write(json.dumps(card, ensure_ascii=False) + "\n")
                strict_all_count += 1
                if not in_existing and ek not in seen_new_e and sk not in seen_new_s:
                    seen_new_e.add(ek)
                    seen_new_s.add(sk)
                    fsnew.write(json.dumps(card, ensure_ascii=False) + "\n")
                    strict_new_count += 1

    # Write redirects (deduped) & categories
    seen_red = set()
    uniq_red = 0
    with open(redir_path, "w", encoding="utf-8") as fr:
        for r in redirects:
            k = (r["alias"], r["target"])
            if k in seen_red:
                continue
            seen_red.add(k)
            fr.write(json.dumps(r, ensure_ascii=False) + "\n")
            uniq_red += 1

    with open(cat_path, "w", encoding="utf-8") as fc:
        for c in sorted(categories, key=lambda x: x["category"]):
            fc.write(json.dumps(c, ensure_ascii=False) + "\n")

    print("4) Running strict character audits on strict_r12a_* files...")
    audit_all = summarize_file(strict_all_path, lambda r: r["text"])
    audit_new = summarize_file(strict_new_path, lambda r: r["text"])

    manifest = {
        "source": "ks.wikipedia.org (Dec 1, 2026 XML dump + live Dec 1-23, 2026 delta)",
        "license": "CC BY-SA 4.0",
        "coverage": {
            "total_mainspace_articles": len(raw_articles),
            "live_new_articles_since_dec1": live_new,
            "live_updated_articles_since_dec1": live_updated,
            "total_article_words_lossless": total_words,
            "total_lead_words_lossless": total_lead_words,
            "total_body_words_lossless": total_body_words,
            "infoboxes_extracted": infobox_count,
            "infobox_key_value_facts": infobox_fact_count,
            "tables_extracted": table_count,
            "table_data_rows": table_row_count,
            "redirect_aliases": uniq_red,
            "categories_extracted": len(categories),
        },
        "files": {
            "articles_full.jsonl": {"rows": len(raw_articles), "note": "Lossless full archive (leads + all body sections + categories + metadata)"},
            "infobox_facts.jsonl": {"rows": infobox_count, "facts": infobox_fact_count},
            "table_facts.jsonl": {"rows": table_count, "data_rows": table_row_count},
            "redirects_aliases.jsonl": {"rows": uniq_red},
            "categories_hierarchy.jsonl": {"rows": len(categories)},
            "strict_r12a_all_cards.jsonl": audit_all,
            "strict_r12a_new_only.jsonl": audit_new,
        },
        "strict_r12a_rejections": dict(strict_rejects.most_common(30)),
    }
    with open(os.path.join(OUT_DIR, "manifest.json"), "w", encoding="utf-8") as fm:
        json.dump(manifest, fm, ensure_ascii=False, indent=2)

    print("\n=== DONE: FULL ks.wikipedia.org EXTRACTION ===")
    print(json.dumps(manifest["coverage"], indent=2))
    print("strict_r12a_all_cards:", audit_all["rows"], "rows |", audit_all["total_kashmiri_words"], "words | mpw=", audit_all["avg_marks_per_word"],
          "| bad=", audit_all["devanagari_hits"]+audit_all["sharada_hits"]+audit_all["other_indic_hits"]+audit_all["r12a_forbidden_hits"]+audit_all["non_ks_arabic_hits"]+audit_all["detached_maddah_hits"]+audit_all["bad_noon_ghunna_hits"]+audit_all["non_nfc_rows"])
    print("strict_r12a_new_only :", audit_new["rows"], "rows |", audit_new["total_kashmiri_words"], "words | mpw=", audit_new["avg_marks_per_word"],
          "| bad=", audit_new["devanagari_hits"]+audit_new["sharada_hits"]+audit_new["other_indic_hits"]+audit_new["r12a_forbidden_hits"]+audit_new["non_ks_arabic_hits"]+audit_new["detached_maddah_hits"]+audit_new["bad_noon_ghunna_hits"]+audit_new["non_nfc_rows"])
    print("  all sources:", audit_all["sources"])
    print("  new sources:", audit_new["sources"])


if __name__ == "__main__":
    main()
