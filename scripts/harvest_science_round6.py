"""Harvest verified CC BY-SA 4.0 core Science, Health/Medicine, Physics, Chemistry,
Biology, Astronomy, Earth Science, Mathematics, Engineering, and CS/AI reference cards
from Wikipedia Vital Articles Level 4 (en.wikipedia.org).

Outputs strictly sanitized RAG-only reference cards (lang="en", trainingEligible=false,
0 Devanagari / 0 Sharada / 0 other Indic / 0 bad Arabic chars) to:
  data/uqab_11/expansion_round6/science_tech_enwiki_cards.jsonl
  data/uqab_11/expansion_round6/manifest.json
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
from ks_validator import (
    DEVANAGARI_RE,
    NON_KS_ARABIC_RE,
    OTHER_INDIC_RE,
    R12A_FORBIDDEN_RE,
    SHARADA_RE,
    exact_key,
)

API = "https://en.wikipedia.org/w/api.php"
UA = {"User-Agent": "uqab-science-round6/1.0 (https://github.com/sameerahmad86232/cipher)"}
OUT_DIR = os.path.join(REPO, "data", "uqab_11", "expansion_round6")

VITAL_PAGES = [
    ("biology_health", "Category:Wikipedia level-4 vital articles in Biology and health sciences"),
    ("physical_sciences", "Category:Wikipedia level-4 vital articles in Physical sciences"),
    ("technology", "Category:Wikipedia level-4 vital articles in Technology"),
    ("mathematics", "Category:Wikipedia level-4 vital articles in Mathematics"),
]

# Extra modern AI / computing / Kashmir-relevant health/agri/climate topics
EXTRA_SCIENCE_TOPICS = [
    "Artificial intelligence", "Large language model", "Machine learning", "Deep learning",
    "Transformer (deep learning architecture)", "Neural network (machine learning)",
    "Natural language processing", "Speech recognition", "Optical character recognition",
    "Generative artificial intelligence", "Retrieval-augmented generation", "Quantum computing",
    "CRISPR", "mRNA vaccine", "Tuberculosis", "Malaria", "Diabetes", "Hypertension",
    "Asthma", "Pneumonia", "Vitamin D", "Oral rehydration therapy", "Antibiotic resistance",
    "Greenhouse effect", "Glacier retreat", "Himalayan ecology", "Snow leopard",
    "Hangul (deer)", "Saffron", "Crocus sativus", "Apple scab", "Hydroelectricity",
    "Solar power", "Lithium-ion battery", "Semiconductor", "Microprocessor",
    "Internet protocol suite", "HTTPS", "Encryption", "Blockchain", "Open-source software",
    "Linux", "Python (programming language)", "JavaScript", "Database", "Cloud computing",
    "James Webb Space Telescope", "Black hole", "Exoplanet", "Photosynthesis", "Cellular respiration",
    "DNA", "RNA", "Protein", "Enzyme", "Mitochondria", "Neuron", "Immune system",
    "Heart", "Lung", "Kidney", "Liver", "Brain", "Blood", "Vaccine", "Antibiotic",
    "Gravity", "Theory of relativity", "Quantum mechanics", "Thermodynamics", "Electromagnetism",
    "Speed of light", "Periodic table", "Atom", "Electron", "Proton", "Neutron",
    "Water", "Carbon dioxide", "Oxygen", "Nitrogen", "Hydrogen", "Ozone layer",
    "Earthquake", "Volcano", "Monsoon", "Plate tectonics", "Water cycle", "Soil erosion",
    "Climate change", "Renewable energy", "Ecosystem", "Biodiversity",
]


def post_json(params: dict[str, str]) -> dict:
    data = urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"}).encode("utf-8")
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


def fetch_vital_links(cat_title: str) -> list[str]:
    titles: list[str] = []
    cont: dict[str, str] = {}
    while True:
        d = post_json({
            "action": "query",
            "list": "categorymembers",
            "cmtitle": cat_title,
            "cmnamespace": "1",  # Talk: pages
            "cmlimit": "500",
            **cont,
        })
        for m in d.get("query", {}).get("categorymembers", []):
            t = m.get("title", "").strip()
            if t.startswith("Talk:"):
                t = t[5:]
            if t and not t.startswith(("List of ", "Outline of ", "Index of ")):
                titles.append(t)
        if "continue" in d:
            cont = d["continue"]
            time.sleep(0.35)
        else:
            break
    return titles


def sanitize_en_card(text: str) -> str:
    txt = unicodedata.normalize("NFC", (text or "").strip())
    txt = DEVANAGARI_RE.sub("", txt)
    txt = SHARADA_RE.sub("", txt)
    txt = OTHER_INDIC_RE.sub("", txt)
    txt = R12A_FORBIDDEN_RE.sub("", txt)
    txt = NON_KS_ARABIC_RE.sub("", txt)
    txt = txt.replace("\u06BA", "ن").replace("\u0653", "")
    txt = re.sub(r"\(\s*[,;:/\-\s]*\)", "", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    if len(txt) > 650:
        cut = txt.rfind(". ", 0, 650)
        txt = txt[:cut + 1] if cut > 280 else txt[:650]
    return txt


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    title_to_domain: dict[str, str] = {}
    for t in EXTRA_SCIENCE_TOPICS:
        title_to_domain.setdefault(t, "ai_tech_health_extra")

    for domain, vpage in VITAL_PAGES:
        links = fetch_vital_links(vpage)
        print(f"Vital list {domain}: {len(links)} links")
        for t in links:
            title_to_domain.setdefault(t, domain)

    all_titles = sorted(title_to_domain.keys())
    print(f"Total unique science/health/tech/math candidate titles: {len(all_titles)}")

    # Avoid duplicating titles already fetched in Round 4 or Round 5 enwiki cards
    existing_titles = set()
    for p in [
        os.path.join(REPO, "data", "uqab_11", "expansion_round4", "enwiki_kashmir_reference_cards.jsonl"),
        os.path.join(REPO, "data", "uqab_11", "expansion_round5", "enwiki_kashmir_round5_cards.jsonl"),
    ]:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    existing_titles.add(json.loads(line)["title"])

    todo = [t for t in all_titles if t not in existing_titles]
    print(f"Titles not already in Round 4/5: {len(todo)}")

    out_path = os.path.join(OUT_DIR, "science_tech_enwiki_cards.jsonl")
    seen_exact = set()
    seen_page_titles = set()
    domain_counts: Counter = Counter()
    saved = 0

    with open(out_path, "w", encoding="utf-8") as fout:
        for i in range(0, len(todo), 20):
            batch = todo[i:i + 20]
            try:
                d = post_json({
                    "action": "query",
                    "titles": "|".join(batch),
                    "redirects": "1",
                    "prop": "extracts|revisions",
                    "exintro": "1",
                    "explaintext": "1",
                    "exlimit": "20",
                    "rvprop": "ids",
                })
            except Exception as e:
                print(f"WARN batch {i} failed: {e}")
                time.sleep(2.0)
                continue

            # Map redirects so we recover domain label
            redir_map = {}
            for rd in d.get("query", {}).get("redirects", []):
                redir_map[rd["to"]] = rd["from"]

            for p in d.get("query", {}).get("pages", []):
                if p.get("missing"):
                    continue
                title = p["title"]
                if title in existing_titles or title in seen_page_titles:
                    continue
                ext = sanitize_en_card(p.get("extract", ""))
                if len(ext) < 80:
                    continue
                k = exact_key(ext)
                if k in seen_exact:
                    continue
                seen_exact.add(k)
                seen_page_titles.add(title)
                revs = p.get("revisions") or []
                revid = revs[0].get("revid", 0) if revs else 0
                orig_title = redir_map.get(title, title)
                domain = title_to_domain.get(title) or title_to_domain.get(orig_title) or "science_general"
                url = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'), safe='')}"
                if revid:
                    url += f"?oldid={revid}"
                fout.write(json.dumps({
                    "title": title,
                    "domain": domain,
                    "lang": "en",
                    "text": ext,
                    "revid": revid,
                    "source_url": url,
                    "source": f"en.wikipedia.org:science ({title})",
                    "license": "CC BY-SA 4.0",
                    "tier": "gold",
                    "trainingEligible": False,
                }, ensure_ascii=False) + "\n")
                domain_counts[domain] += 1
                saved += 1

            if (i // 20) % 25 == 0 and i > 0:
                print(f"Progress: {i}/{len(todo)} -> saved {saved} science cards")
            time.sleep(0.45)

    manifest = {
        "round": "expansion_round6_science_tech",
        "source": "en.wikipedia.org Vital Articles Level 4 (Biology/Health, Physical Sciences, Technology, Mathematics) + core AI/CS/health/climate topics",
        "license": "CC BY-SA 4.0",
        "trainingEligible": False,
        "purpose": "RAG factual grounding across science, medicine, health, physics, chemistry, biology, astronomy, earth science, math, engineering, CS & AI (sanitized: 0 Devanagari/Sharada/other Indic/bad Arabic chars).",
        "total_cards": saved,
        "counts_by_domain": dict(domain_counts),
        "file": "data/uqab_11/expansion_round6/science_tech_enwiki_cards.jsonl",
    }
    with open(os.path.join(OUT_DIR, "manifest.json"), "w", encoding="utf-8") as fm:
        json.dump(manifest, fm, ensure_ascii=False, indent=2)

    print(f"\nROUND 6 SCIENCE DONE: {saved} verified cards -> {out_path}")
    print("By domain:", dict(domain_counts))


if __name__ == "__main__":
    main()
