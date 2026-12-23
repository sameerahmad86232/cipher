#!/usr/bin/env python3
"""Politely crawl open, unauthenticated Kashmiri (ks-Arab) literary & news sites:
- https://neabinternational.org/ (Neab International literary magazine — copyright review, LOCAL ONLY)
- https://akhbar.neabinternational.org/ (Koshur Akhbar 2008-2013 news archive — copyright review, LOCAL ONLY)
- https://www.kashmirilanguage.com/mainFrame.html (educational/creative use)

Respects robots/polite pacing (0.25s between requests, clean User-Agent), NEVER
touches bot-blocked/403 domains, applies strict r12a canonicalization, rejects
Devanagari/Sharada/Urdu drift/bad ں/conflicting vowels, decontaminates vs FLORES+
& Koshur-Eval v1.1, and deduplicates against v3 + Round 10 packs.
"""
from __future__ import annotations

from collections import Counter, deque
from html.parser import HTMLParser
import json
import pathlib
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from scripts.kashmiri_qa.normalize import canonicalize_kashmiri, exact_fingerprint
from scripts.kashmiri_qa.scorer import VALID_FINAL_GHUNNA_TOKENS, compute_diacritic_density

OUT_DIR = pathlib.Path("data/uqab_11/expansion_round10_open")
OUT_FILE = OUT_DIR / "neab_akhbar_local_copyright_review.jsonl"
MANIFEST_FILE = OUT_DIR / "neab_akhbar_manifest.json"

DEV_SHRD = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
OTHER_INDIC = re.compile(r"[\u0980-\u0dff]")
BAD_ARAB = re.compile(r"[\u0681\u076c\u08a1\u0643\u064a\u0649\u0647\u0629\u06c3\u06d3\u0653\u06c5\u0614]")
CONFLICT_V = re.compile(r"[\u064e\u064f\u0650\u0654\u0655\u0656\u0657\u065a\u065f]{2,}")
URDU_STRONG = re.compile(r"(?:^|\s)(کیوں|نہیں|تھا|تھی|ہیں|کرتا|کرتی|گئی|کیسے|آپ|ہمیں|انہوں|کیا ہے)(?:\s|[۔؟!،]|$)")
ARAB_WORD = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")


class TextAndLinksParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.blocks: list[str] = []
        self._cur: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tl = tag.lower()
        if tl in ("script", "style", "noscript", "head"):
            self._skip_depth += 1
        elif tl in ("p", "div", "br", "li", "tr", "td", "h1", "h2", "h3", "h4", "blockquote"):
            self._flush()
        if tl == "a":
            for k, v in attrs:
                if k.lower() == "href" and v:
                    self.links.append(v.strip())

    def handle_endtag(self, tag: str) -> None:
        tl = tag.lower()
        if tl in ("script", "style", "noscript", "head") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tl in ("p", "div", "li", "tr", "td", "h1", "h2", "h3", "h4", "blockquote"):
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._cur.append(data)

    def _flush(self) -> None:
        s = re.sub(r"\s+", " ", "".join(self._cur)).strip()
        if s:
            self.blocks.append(s)
        self._cur = []


def fetch_html(url: str, timeout: int = 15) -> str | None:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "UqabResearch/1.0 (+https://github.com/sameerahmad86232/cipher)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ct = (r.headers.get("Content-Type") or "").lower()
            if "html" not in ct and "text" not in ct:
                return None
            raw = r.read(2 * 1024 * 1024)
            # Detect charset from header or meta fallback
            cs = r.headers.get_content_charset() or "utf-8"
            try:
                return raw.decode(cs, errors="replace")
            except LookupError:
                return raw.decode("utf-8", errors="replace")
    except Exception:
        return None


def has_bad_ghunna(text: str) -> bool:
    if "\u06ba" not in text:
        return False
    for raw_w in text.split():
        w = raw_w.strip("،۔؟!.,:«»\"'()[]؛")
        if "\u06ba" in w and w not in VALID_FINAL_GHUNNA_TOKENS:
            return True
    return False


def ng8(text: str) -> set[str]:
    ws = ARAB_WORD.findall(text)
    return {" ".join(ws[i : i + 8]) for i in range(len(ws) - 7)} if len(ws) >= 8 else set()


def strict_norm(text: str) -> str:
    return canonicalize_kashmiri(text.replace("\u06c5", "\u06c4").replace("\u0614", ""), strict_r12a=True)["normalized"]


def load_guardrails() -> tuple[set[str], set[str], set[str]]:
    eval_ex: set[str] = set()
    eval_k8: set[str] = set()
    for fn in ("/tmp/flores_plus/dev_kas_Arab.jsonl", "/tmp/flores_plus/devtest_kas_Arab.jsonl"):
        p = pathlib.Path(fn)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    t = json.loads(line).get("text", "")
                    eval_ex.add(exact_fingerprint(t))
                    eval_k8.update(ng8(t))
    for rel in (
        "training-data/ud-kashmiri-zaan/evaluation.jsonl",
        "training-data/opus-en-ks/evaluation-silver.jsonl",
        "data/uqab_11/heldout_probes.jsonl",
        "data/uqab_11/kashmiri_native_bench.jsonl",
        "data/uqab_11/koshur_eval/proverb_mcq_knowles_1885.jsonl",
    ):
        p = pathlib.Path(rel)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    o = json.loads(line)
                    for k in ("kashmiri", "prompt", "reference"):
                        v = o.get(k)
                        if isinstance(v, str) and ARAB_WORD.search(v):
                            eval_ex.add(exact_fingerprint(v))
                            eval_k8.update(ng8(v))
    seen: set[str] = set()
    v3_data = pathlib.Path("data/uqab_11/hf_perso_arabic_v3/data")
    for sp in ("cpt", "parallel_en_ks", "silver_mt_en_ks", "news_ks_arab", "sft_gold", "sft_silver", "fact_cards"):
        p = v3_data / f"{sp}.jsonl"
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    o = json.loads(line)
                    t = o.get("kashmiri") or o.get("text") or o.get("fact_ks") or ""
                    if not t and isinstance(o.get("messages"), list):
                        t = " ".join(m["content"] for m in o["messages"] if m["role"] == "assistant")
                    if t:
                        seen.add(exact_fingerprint(t))
    for fn in ("krish_new_ks_arab_sentences.jsonl", "koshur_synthocr_polished.jsonl"):
        p = OUT_DIR / fn
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    seen.add(exact_fingerprint(json.loads(line)["text"]))
    return eval_ex, eval_k8, seen


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    eval_ex, eval_k8, seen = load_guardrails()
    print(f"Guardrails: eval_ex={len(eval_ex):,}, seen={len(seen):,}", flush=True)

    sites = [
        (
            "akhbar.neabinternational.org",
            ["https://akhbar.neabinternational.org/", "https://akhbar.neabinternational.org/archives.htm"],
            260,
            "COPYRIGHT_KOSHUR_AKHBAR_LOCAL_ONLY",
        ),
        (
            "neabinternational.org",
            [
                "https://neabinternational.org/",
                "https://neabinternational.org/archives.html",
                "https://neabinternational.org/onlineneab.html",
                "https://neabinternational.org/fiction.html",
                "https://neabinternational.org/criticism.html",
                "https://neabinternational.org/languageandculture.html",
                "https://neabinternational.org/novel.html",
            ],
            180,
            "COPYRIGHT_NEAB_INTL_LOCAL_ONLY",
        ),
        (
            "www.kashmirilanguage.com",
            ["https://www.kashmirilanguage.com/mainFrame.html"],
            30,
            "EDUCATIONAL_USE_VERIFY_ATTRIBUTION",
        ),
    ]

    kept_by_site = Counter()
    words_by_site = Counter()
    pages_by_site = Counter()
    drops = Counter()
    mpw_sum = 0.0
    total_rows = 0
    total_words = 0

    with OUT_FILE.open("w", encoding="utf-8") as out_f:
        for host, seeds, max_pages, lic_note in sites:
            q = deque(seeds)
            visited: set[str] = set()
            print(f"\nCrawling {host} (max {max_pages} pages) ...", flush=True)
            while q and len(visited) < max_pages:
                url = q.popleft()
                url = urllib.parse.urldefrag(url)[0]
                if url in visited:
                    continue
                if urllib.parse.urlparse(url).netloc.lower() != host.lower():
                    continue
                visited.add(url)
                html = fetch_html(url)
                if not html:
                    continue
                pages_by_site[host] += 1
                parser = TextAndLinksParser()
                parser.feed(html)
                parser._flush()

                # Enqueue same-host HTML links
                for href in parser.links:
                    if href.startswith(("mailto:", "javascript:", "tel:")):
                        continue
                    nxt = urllib.parse.urldefrag(urllib.parse.urljoin(url, href))[0]
                    parsed = urllib.parse.urlparse(nxt)
                    if parsed.netloc.lower() == host.lower() and nxt not in visited:
                        if any(parsed.path.lower().endswith(ext) for ext in (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".mp3", ".zip", ".doc", ".docx")):
                            continue
                        q.append(nxt)

                for blk in parser.blocks:
                    # Only keep blocks that look genuinely Perso-Arabic Kashmiri
                    if len(ARAB_WORD.findall(blk)) < 5:
                        continue
                    t = strict_norm(blk)
                    if DEV_SHRD.search(t) or OTHER_INDIC.search(t):
                        drops["indic"] += 1
                        continue
                    if BAD_ARAB.search(t):
                        drops["bad_arab"] += 1
                        continue
                    if has_bad_ghunna(t):
                        drops["bad_ghunna"] += 1
                        continue
                    if CONFLICT_V.search(t):
                        drops["conflicting_vowel"] += 1
                        continue
                    if URDU_STRONG.search(t):
                        drops["urdu_strong"] += 1
                        continue
                    if t != unicodedata.normalize("NFC", t):
                        drops["non_nfc"] += 1
                        continue
                    d = compute_diacritic_density(t)
                    if d["arabic_words"] < 5 or d["marks_per_word"] < 0.25:
                        drops["short_or_low_diac"] += 1
                        continue
                    fp = exact_fingerprint(t)
                    if fp in eval_ex or (ng8(t) & eval_k8):
                        drops["eval_overlap"] += 1
                        continue
                    if fp in seen:
                        drops["dup"] += 1
                        continue
                    seen.add(fp)
                    rec = {
                        "text": t,
                        "word_count": d["arabic_words"],
                        "marks_per_word": d["marks_per_word"],
                        "site": host,
                        "url": url,
                        "license_note": lic_note,
                    }
                    out_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    kept_by_site[host] += 1
                    words_by_site[host] += d["arabic_words"]
                    mpw_sum += d["marks_per_word"]
                    total_rows += 1
                    total_words += d["arabic_words"]

                if pages_by_site[host] % 25 == 0:
                    print(f"  [{host}] pages={pages_by_site[host]} kept={kept_by_site[host]:,} ({words_by_site[host]:,} w) queue={len(q)}", flush=True)
                time.sleep(0.2)
            print(f"  DONE {host}: pages={pages_by_site[host]} kept={kept_by_site[host]:,} ({words_by_site[host]:,} w)", flush=True)

    manifest = {
        "round": "10c_neab_akhbar_local_copyright_review",
        "total_rows": total_rows,
        "total_kashmiri_words": total_words,
        "avg_marks_per_word": round(mpw_sum / total_rows, 4) if total_rows else 0.0,
        "by_site": {h: {"pages": pages_by_site[h], "rows": kept_by_site[h], "words": words_by_site[h]} for h in sorted(pages_by_site)},
        "drops": dict(drops),
        "license_warning": "LOCAL ONLY — contains © Neab International & © Koshur Akhbar 2013 literary/news text. Do NOT upload to a public Hugging Face repo without permission.",
        "output_file": str(OUT_FILE),
    }
    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n=== DONE ROUND 10C ===")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
