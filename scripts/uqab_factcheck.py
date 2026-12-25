"""Python fact-check pass verifying dates, numbers, and proper names in an answer against retrieved cards."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

DIGIT_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
NAME_STOPWORDS = {
    "The", "This", "That", "These", "Those", "There", "Here", "When", "Where", "Which", "What",
    "With", "From", "Into", "After", "Before", "During", "Between", "About", "Also", "However",
    "Kashmir", "Kashmiri", "Koshur", "English", "Urdu", "Arabic", "India", "Indian", "Yes", "No",
    "January", "February", "March", "April", "June", "July", "August", "September", "October",
    "November", "December", "Century", "Modern", "Ancient", "Traditional", "Famous", "Major",
}


def strip_marks(s: str) -> str:
    n = unicodedata.normalize("NFD", str(s or "").translate(DIGIT_MAP))
    return (
        "".join(c for c in n if not unicodedata.category(c).startswith("M"))
        .replace("\u0640", "")
        .replace("ك", "ک")
        .replace("ڪ", "ک")
        .replace("ي", "ی")
        .replace("ى", "ی")
        .lower()
    )


def extract_claims(text: str) -> dict[str, list[str]]:
    norm = str(text or "").translate(DIGIT_MAP)
    years = sorted({m.group(1) for m in re.finditer(r"\b(1\d{3}|20\d{2}|[3-9]\d{2})\b", norm) if 500 <= int(m.group(1)) <= 2099})
    year_set = set(years)
    numbers = []
    for m in re.finditer(r"\b(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(%|km|ft|m|cm|kg|g|days?|years?)?\b", norm, re.IGNORECASE):
        raw = m.group(1).replace(",", "")
        if raw in year_set or (len(raw) == 1 and int(raw) <= 4 and not m.group(2)):
            continue
        if raw not in numbers:
            numbers.append(raw)
    names = []
    for m in re.finditer(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){0,2})\b", norm):
        parts = [p for p in m.group(1).split() if p not in NAME_STOPWORDS]
        if parts:
            cand = " ".join(parts)
            if cand not in names:
                names.append(cand)
    return {"years": years, "numbers": numbers, "names": names}


def fact_check_answer(answer_text: str, retrieved_cards: list[dict[str, Any]], abstained: bool = False) -> dict[str, Any]:
    if abstained or not retrieved_cards:
        return {
            "verified": False,
            "action": "abstain" if abstained else "unverified_no_source",
            "score": 0.0,
            "supported_claims": [],
            "unsupported_claims": [],
            "warnings": ["No verified card matched this query." if abstained else "No retrieved card available."],
        }
    evidence = strip_marks(" ".join(f"{c.get('title','')} {c.get('src','')} {c.get('text','')}" for c in retrieved_cards))
    evidence_compact = evidence.replace(",", "")
    claims = extract_claims(answer_text)
    supported = []
    unsupported = []

    for y in claims["years"]:
        (supported if y in evidence_compact else unsupported).append({"kind": "year", "value": y})
    for n in claims["numbers"]:
        pat = re.compile(rf"(?<!\d){re.escape(n)}(?!\d)")
        (supported if pat.search(evidence_compact) else unsupported).append({"kind": "number", "value": n})
    evidence_text_only = " ".join(f"{c.get('title','')} {c.get('text','')}" for c in retrieved_cards)
    evidence_has_latin = bool(re.search(r"[a-z]{3,}", evidence_text_only))
    for nm in claims["names"]:
        nl = strip_marks(nm)
        parts = [p for p in nl.split() if len(p) >= 3]
        ok = nl in evidence or (bool(parts) and all(p in evidence for p in parts))
        if ok:
            supported.append({"kind": "name", "value": nm})
        elif not evidence_has_latin:
            unsupported.append({"kind": "name_cross_script", "value": nm})
        else:
            unsupported.append({"kind": "name", "value": nm})

    hard_unsup = [u for u in unsupported if u["kind"] != "name_cross_script"]
    total = len(supported) + len(hard_unsup)
    score = 1.0 if total == 0 else round(len(supported) / total, 3)
    bad_dn = [u for u in hard_unsup if u["kind"] in ("year", "number")]
    verified = not bad_dn and not (total >= 2 and score < 0.5)
    action = "pass" if verified and not hard_unsup else ("warn" if not verified else "warn_soft")
    warnings = []
    if bad_dn:
        warnings.append("Unverified year/number(s): " + ", ".join(u["value"] for u in bad_dn))
    bad_nm = [u for u in hard_unsup if u["kind"] == "name"]
    if bad_nm:
        warnings.append("Unverified proper name(s): " + ", ".join(u["value"] for u in bad_nm))

    return {
        "verified": verified,
        "action": action,
        "score": score,
        "supported_claims": supported,
        "unsupported_claims": unsupported,
        "warnings": warnings,
    }


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3:
        print(json.dumps(fact_check_answer(sys.argv[1], json.loads(sys.argv[2])), ensure_ascii=False, indent=2))
