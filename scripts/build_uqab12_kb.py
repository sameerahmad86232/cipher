"""Build the unified 50K+ verified Uqab 1.2 knowledge card store from:
1. Existing curated uqab-chat/data/rag_docs.json (8,558 docs: grammar, culture, history, crafts, literature, proverbs, wiki)
2. Full ks.wikipedia.org strict_r12a_all_cards.jsonl (leads + ALL body sections + Kashmiri infobox summaries)
3. Structured ks.wikipedia.org infobox_facts.jsonl -> atomic verified fact cards (30K+ facts)
4. Structured ks.wikipedia.org table_facts.jsonl -> row-group verified fact cards
5. Round 3 lexicon_new_ks_arab.jsonl (google/smol gatitos) & gold en.wiktionary usage examples
6. Existing uqab-chat/data/rag_lexicon.json -> optional verified dictionary entries (kept separate for exact gloss lookup)
7. Round 3 redirects_aliases.jsonl -> compact Kashmiri redirect alias table

Outputs:
- data/uqab_11/knowledge_base_v2/cards.jsonl         (rich canonical 50K+ card store with URL + license + tier)
- data/uqab_11/knowledge_base_v2/manifest.json       (exact counts, sources, licenses, character audit)
- uqab-chat/data/rag_docs_v2.json                    (compact Vercel-ready card array for _rag.js)
- uqab-chat/data/rag_aliases.json                    (compact Kashmiri redirect alias map for _rag.js)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from typing import Any

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from ks_validator import (
    audit_ks_text,
    dedup_key,
    exact_key,
    is_clean_ks_arab,
    normalize_ks_text,
)

EXISTING_RAG = os.path.join(REPO, "uqab-chat", "data", "rag_docs.json")
R3_DIR = os.path.join(REPO, "data", "uqab_11", "expansion_round3")
KSWIKI_DIR = os.path.join(R3_DIR, "ks_wikipedia_complete")
OUT_DIR = os.path.join(REPO, "data", "uqab_11", "knowledge_base_v2")
CHAT_DATA = os.path.join(REPO, "uqab-chat", "data")

AR_RE = re.compile(r"[\u0620-\u06D5]")


def card_id(prefix: str, key: str) -> str:
    return f"{prefix}_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def strip_marks(s: str) -> str:
    n = unicodedata.normalize("NFD", str(s or ""))
    return "".join(c for c in n if not unicodedata.category(c).startswith("M")).replace("\u0640", "")


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(CHAT_DATA, exist_ok=True)

    cards: list[dict[str, Any]] = []
    seen_exact: set[str] = set()
    seen_skel: set[str] = set()
    counts_by_type: Counter = Counter()
    counts_by_license: Counter = Counter()
    counts_by_tier: Counter = Counter()
    skipped_dups: Counter = Counter()
    skipped_quality: Counter = Counter()

    def add_card(
        prefix: str,
        t: str,
        title: str,
        text: str,
        src: str,
        url: str,
        lic: str,
        tier: str = "gold",
        section: str = "",
        require_ks_clean: bool = False,
        min_words: int = 3,
    ) -> bool:
        raw_text = str(text or "").strip()
        if not raw_text:
            return False
        if require_ks_clean:
            raw_text = normalize_ks_text(raw_text)
            ok, reason, audit = is_clean_ks_arab(
                raw_text, min_words=min_words, min_marks_per_word=0.0, max_latin_ratio=0.45, reject_urdu_hits=2
            )
            if not ok:
                skipped_quality[f"{t}:{reason}"] += 1
                return False
            mpw = audit["marks_per_word"]
            wc = audit["word_count"]
        else:
            raw_text = unicodedata.normalize("NFC", raw_text)
            a = audit_ks_text(raw_text)
            mpw = a["marks_per_word"]
            wc = a["word_count"]

        ek = exact_key(raw_text)
        sk = dedup_key(raw_text) if AR_RE.search(raw_text) else ek
        if ek in seen_exact or (len(sk) > 0 and sk in seen_skel):
            skipped_dups[t] += 1
            return False
        seen_exact.add(ek)
        seen_skel.add(sk)

        cid = card_id(prefix, f"{title}|{section}|{raw_text[:200]}")
        card = {
            "id": cid,
            "t": t,
            "title": unicodedata.normalize("NFC", str(title or "").strip()),
            "section": unicodedata.normalize("NFC", str(section or "").strip()),
            "text": raw_text,
            "src": src,
            "url": url,
            "license": lic,
            "tier": tier,
            "marks_per_word": mpw,
            "word_count": wc,
        }
        cards.append(card)
        counts_by_type[t] += 1
        counts_by_license[lic] += 1
        counts_by_tier[tier] += 1
        return True

    # 1. Existing curated uqab-chat/data/rag_docs.json (8,558 docs — preserve ALL grammar/culture/history/wiki cards!)
    if os.path.exists(EXISTING_RAG):
        existing = json.load(open(EXISTING_RAG, encoding="utf-8"))
        for d in existing:
            t = d.get("t") or "ref"
            src = d.get("src") or "Uqab Verified Reference"
            is_wiki = t == "wiki" or "wikipedia" in src.lower()
            lic = "CC BY-SA 4.0" if is_wiki else "Uqab Verified Reference (existing rag_docs.json)"
            url = d.get("url") or ""
            if not url and is_wiki and d.get("title"):
                import urllib.parse
                url = "https://ks.wikipedia.org/wiki/" + urllib.parse.quote(d["title"].replace(" ", "_"), safe="")
            add_card(
                prefix="r1",
                t=t,
                title=d.get("title", ""),
                text=d.get("text", ""),
                src=src,
                url=url,
                lic=lic,
                tier="gold" if t != "wiki" else "silver",
                require_ks_clean=False,  # Keep existing curated EN/bilingual grammar & heritage cards intact
            )
    print(f"After existing rag_docs.json: {len(cards)} cards")

    # 2. Full ks.wikipedia.org strict r12a verified cards (leads + ALL body sections + infobox summaries)
    strict_path = os.path.join(KSWIKI_DIR, "strict_r12a_all_cards.jsonl")
    if os.path.exists(strict_path):
        with open(strict_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                part = r.get("part", "body")
                t = f"wiki_{part}"
                src = f"ks.wikipedia.org ({r.get('title', '')}" + (f" § {r.get('section', '')}" if r.get("section") and part == "body" else "") + ")"
                add_card(
                    prefix=f"kw_{part[0]}",
                    t=t,
                    title=r.get("title", ""),
                    section=r.get("section", ""),
                    text=r.get("text", ""),
                    src=src,
                    url=r.get("source_url", ""),
                    lic=r.get("license", "CC BY-SA 4.0"),
                    tier=r.get("tier", "silver"),
                    require_ks_clean=True,
                    min_words=4 if part != "infobox" else 3,
                )
    print(f"After strict_r12a_all_cards.jsonl: {len(cards)} cards")

    # 3. Structured ks.wikipedia.org Infobox atomic fact cards (strictly clean r12a or factual numeric/date rows)
    ib_path = os.path.join(KSWIKI_DIR, "infobox_facts.jsonl")
    if os.path.exists(ib_path):
        with open(ib_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                title_raw = r.get("title", "")
                title = normalize_ks_text(title_raw)
                ok_t, _, _ = is_clean_ks_arab(title, min_words=1, reject_urdu_hits=None, max_latin_ratio=0.7)
                if not ok_t:
                    continue
                url = r.get("source_url", "")
                tmpl = r.get("template", "Infobox")
                for k, v in (r.get("facts") or {}).items():
                    vs = str(v).strip()
                    if len(vs) < 2 or len(vs) > 220:
                        continue
                    # Keep factual keys that contain Kashmiri text, dates/years, or concise proper names
                    has_ar = bool(AR_RE.search(vs))
                    has_num = bool(re.search(r"\d", vs))
                    if not (has_ar or has_num):
                        continue
                    fact_txt = f"{title} — {k}: {vs}"
                    add_card(
                        prefix="ibf",
                        t="wiki_fact",
                        title=f"{title} ({k})",
                        section=tmpl,
                        text=fact_txt,
                        src=f"ks.wikipedia.org Infobox ({title})",
                        url=url,
                        lic="CC BY-SA 4.0",
                        tier="gold" if has_ar else "silver",
                        require_ks_clean=True,
                        min_words=1,
                    )
    print(f"After infobox_facts.jsonl: {len(cards)} cards")

    # 4. Structured ks.wikipedia.org table row cards (Kashmiri factual rows)
    tb_path = os.path.join(KSWIKI_DIR, "table_facts.jsonl")
    if os.path.exists(tb_path):
        with open(tb_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                title = normalize_ks_text(r.get("title", ""))
                ok_t, _, _ = is_clean_ks_arab(title, min_words=1, reject_urdu_hits=None, max_latin_ratio=0.7)
                if not ok_t:
                    continue
                headers = [normalize_ks_text(h) for h in (r.get("headers") or [])]
                url = r.get("source_url", "")
                cap = normalize_ks_text(r.get("caption", ""))
                # Group rows in compact readable cards of up to 4 rows? Or individual rich rows!
                for row in (r.get("rows") or [])[:40]:
                    vals = [normalize_ks_text(c) for c in row]
                    if not any(AR_RE.search(v) for v in vals):
                        continue
                    pairs = []
                    for idx, v in enumerate(vals):
                        if not v:
                            continue
                        h = headers[idx] if idx < len(headers) and headers[idx] else ""
                        pairs.append(f"{h}: {v}" if h else v)
                    if not pairs:
                        continue
                    joined = " | ".join(pairs)
                    if len(joined) < 12 or len(joined) > 400:
                        continue
                    txt = f"{title}" + (f" ({cap})" if cap else "") + f" — {joined}"
                    add_card(
                        prefix="tbl",
                        t="wiki_table",
                        title=title,
                        section=cap or "Table",
                        text=txt,
                        src=f"ks.wikipedia.org Table ({title})",
                        url=url,
                        lic="CC BY-SA 4.0",
                        tier="silver",
                        require_ks_clean=True,
                        min_words=2,
                    )
    print(f"After table_facts.jsonl: {len(cards)} cards")

    # 5. Round 3 gold en.wiktionary usage examples + silver google/smol sentences + gatitos lexicon cards
    para_path = os.path.join(R3_DIR, "parallel_new_en_ks.jsonl")
    if os.path.exists(para_path):
        with open(para_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                src = r.get("source", "")
                is_wikt = "wiktionary" in src
                t = "usage_example" if is_wikt else "parallel_ref"
                tier = "gold" if is_wikt else "silver"
                txt = f"{r['kashmiri']} — {r['english']}"
                add_card(
                    prefix="ux" if is_wikt else "par",
                    t=t,
                    title=r["kashmiri"][:60],
                    section=src,
                    text=txt,
                    src=src,
                    url=r.get("source_url", ""),
                    lic=r.get("license", "CC BY-SA 4.0"),
                    tier=tier,
                    require_ks_clean=True,
                    min_words=2,
                )

    lex_path = os.path.join(R3_DIR, "lexicon_new_ks_arab.jsonl")
    if os.path.exists(lex_path):
        with open(lex_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                txt = f"{r['kashmiri']} = {r['definition_en']}"
                add_card(
                    prefix="glx",
                    t="lexicon_card",
                    title=r["kashmiri"],
                    section="google/smol:gatitos",
                    text=txt,
                    src="google/smol:gatitos_en_ks",
                    url=r.get("source_url", ""),
                    lic=r.get("license", "CC-BY 4.0"),
                    tier=r.get("tier", "silver"),
                    require_ks_clean=True,
                    min_words=1,
                )
    print(f"After parallel & lexicon: {len(cards)} cards")

    # 5b. Round 4: en.wikipedia Kashmir cultural/folk/geo reference cards (lang="en", CC BY-SA 4.0) & r12a-clean Wiktionary forms
    r4_dir = os.path.join(REPO, "data", "uqab_11", "expansion_round4")
    r4_en = os.path.join(r4_dir, "enwiki_kashmir_reference_cards.jsonl")
    if os.path.exists(r4_en):
        with open(r4_en, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                add_card(
                    prefix="enw",
                    t="enwiki_kashmir_ref",
                    title=r["title"],
                    section=r.get("section", "Overview"),
                    text=r["text"],
                    src=r["source"],
                    url=r.get("source_url", ""),
                    lic=r.get("license", "CC BY-SA 4.0"),
                    tier="gold",
                    require_ks_clean=False,  # English reference card for RAG grounding only
                )

    r4_wikt = os.path.join(r4_dir, "en_wiktionary_forms_ks_arab.jsonl")
    if os.path.exists(r4_wikt):
        with open(r4_wikt, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                txt = f"{r['kashmiri']} = {r['definition_en']}"
                add_card(
                    prefix="wkf",
                    t="lexicon_card",
                    title=r["kashmiri"],
                    section="en.wiktionary:forms",
                    text=txt,
                    src=r.get("source", "en.wiktionary.org:non_lemma_and_forms"),
                    url=r.get("source_url", ""),
                    lic=r.get("license", "CC BY-SA 4.0"),
                    tier=r.get("tier", "silver"),
                    require_ks_clean=True,
                    min_words=1,
                )
    print(f"After Round 4 Kashmir ref & Wiktionary forms: {len(cards)} cards")

    # 5c. Round 5: meta.wikimedia ks-arab + cached ks.vikaspedia.in + extended Kashmir enwiki/wikivoyage cards
    r5_dir = os.path.join(REPO, "data", "uqab_11", "expansion_round5")
    for fname, t_name, req_clean in [
        ("meta_wikimedia_ks_arab.jsonl", "meta_wikimedia_ks", True),
        ("vikaspedia_ks_arab_cached.jsonl", "vikaspedia_ks", True),
        ("enwiki_kashmir_round5_cards.jsonl", "enwiki_kashmir_ref", False),
    ]:
        fpath = os.path.join(r5_dir, fname)
        if not os.path.exists(fpath):
            continue
        with open(fpath, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                add_card(
                    prefix="r5",
                    t=t_name,
                    title=r.get("title", r.get("source", "")),
                    section=r.get("section", ""),
                    text=r.get("text", ""),
                    src=r.get("source", fname),
                    url=r.get("source_url", ""),
                    lic=r.get("license", "CC BY-SA 4.0"),
                    tier=r.get("tier", "silver"),
                    require_ks_clean=req_clean,
                    min_words=4 if req_clean else 1,
                )
    print(f"After Round 5 meta.wikimedia, Vikaspedia & extended Kashmir ref: {len(cards)} cards")

    # 5d. Round 6: Wikipedia Vital Articles Level 4 Science, Health, Medicine, Tech, AI & Math cards (lang="en", RAG only)
    r6_path = os.path.join(REPO, "data", "uqab_11", "expansion_round6", "science_tech_enwiki_cards.jsonl")
    if os.path.exists(r6_path):
        with open(r6_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                add_card(
                    prefix="sci",
                    t="science_ref",
                    title=r.get("title", ""),
                    section=r.get("domain", "science"),
                    text=r.get("text", ""),
                    src=r.get("source", "en.wikipedia.org:science"),
                    url=r.get("source_url", ""),
                    lic=r.get("license", "CC BY-SA 4.0"),
                    tier="gold",
                    require_ks_clean=False,  # Already sanitized (0 Indic/bad Arabic chars)
                )
    print(f"After Round 6 science/health/tech/math cards: {len(cards)} cards")

    # 6. Write rich canonical cards.jsonl
    cards_jsonl = os.path.join(OUT_DIR, "cards.jsonl")
    with open(cards_jsonl, "w", encoding="utf-8") as f:
        for c in cards:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    # 7. Write compact Vercel-ready rag_docs_v2.json (keep all high-value cards with short keys)
    compact = []
    for c in cards:
        compact.append({
            "id": c["id"],
            "t": c["t"],
            "src": c["src"],
            "title": c["title"],
            "text": c["text"],
            **({"url": c["url"]} if c["url"] else {}),
            **({"lic": c["license"]} if c["license"] else {}),
            **({"tier": c["tier"]} if c["tier"] else {}),
        })
    rag_v2_path = os.path.join(CHAT_DATA, "rag_docs_v2.json")
    with open(rag_v2_path, "w", encoding="utf-8") as f:
        json.dump(compact, f, ensure_ascii=False, separators=(",", ":"))

    # 8. Build compact redirect aliases map for _rag.js (alias_skel -> target_skel + target_title)
    alias_path = os.path.join(KSWIKI_DIR, "redirects_aliases.jsonl")
    alias_map: dict[str, str] = {}
    if os.path.exists(alias_path):
        with open(alias_path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                a = strip_marks(r.get("alias", "")).strip().lower()
                tgt = strip_marks(r.get("target", "")).strip().lower()
                if a and tgt and a != tgt and len(a) >= 2 and len(tgt) >= 2:
                    alias_map[a] = tgt
    rag_alias_path = os.path.join(CHAT_DATA, "rag_aliases.json")
    with open(rag_alias_path, "w", encoding="utf-8") as f:
        json.dump(alias_map, f, ensure_ascii=False, separators=(",", ":"))

    # 9. Audit newly added cards strictly (skip legacy r1 rows which mix English prose)
    bad = Counter()
    total_ks_words = 0
    total_ks_marks = 0
    for c in cards:
        if c["id"].startswith("r1_"):
            continue
        a = audit_ks_text(c["text"])
        bad["devanagari"] += a["devanagari"]
        bad["sharada"] += a["sharada"]
        bad["other_indic"] += a["other_indic"]
        bad["r12a_forbidden"] += a["r12a_forbidden"]
        bad["non_ks_arabic"] += a["non_ks_arabic"]
        bad["detached_maddah"] += a["detached_maddah"]
        bad["bad_noon_ghunna"] += a["bad_noon_ghunna"]
        bad["non_nfc"] += a["non_nfc"]
        total_ks_words += a["word_count"]
        total_ks_marks += a["total_marks"]

    rag_v2_mb = os.path.getsize(rag_v2_path) / (1024 * 1024)
    alias_kb = os.path.getsize(rag_alias_path) / 1024

    manifest = {
        "name": "Uqab 1.2 Verified Knowledge Base v2",
        "total_cards": len(cards),
        "new_cards_added_over_v1_rag": len(cards) - sum(1 for c in cards if c["id"].startswith("r1_")),
        "counts_by_type": dict(counts_by_type),
        "counts_by_tier": dict(counts_by_tier),
        "counts_by_license": dict(counts_by_license),
        "skipped_duplicates": dict(skipped_dups),
        "skipped_quality_top20": dict(skipped_quality.most_common(20)),
        "redirect_aliases_count": len(alias_map),
        "new_cards_strict_script_audit": {
            **dict(bad),
            "total_kashmiri_words": total_ks_words,
            "avg_marks_per_word": round(total_ks_marks / total_ks_words, 4) if total_ks_words else 0.0,
        },
        "artifacts": {
            "cards_jsonl": "data/uqab_11/knowledge_base_v2/cards.jsonl",
            "rag_docs_v2_json": f"uqab-chat/data/rag_docs_v2.json ({rag_v2_mb:.2f} MB)",
            "rag_aliases_json": f"uqab-chat/data/rag_aliases.json ({alias_kb:.1f} KB)",
        },
    }
    with open(os.path.join(OUT_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print("\n=== KNOWLEDGE BASE V2 BUILT ===")
    print(f"TOTAL VERIFIED CARDS : {len(cards):,}")
    print(f"rag_docs_v2.json     : {rag_v2_mb:.2f} MB")
    print(f"rag_aliases.json     : {alias_kb:.1f} KB ({len(alias_map):,} aliases)")
    print(f"Counts by type       : {dict(counts_by_type)}")
    print(f"New-card audit errs  : {sum(bad.values())} -> {dict(bad)}")


if __name__ == "__main__":
    main()
