#!/usr/bin/env python3
"""Extract Kashmiri-only text from the attributed Kaggle Indic Wikipedia archive."""
import argparse
import csv
import io
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "training-data/indic-wikipedia-kashmiri"
LICENSE = "CC BY-SA 4.0"
DATASET = "Indic Wikipedia Text Corpus: 20 Languages"
DATASET_URL = "https://www.kaggle.com/datasets/mansiaggarwal88/indian-language-wikipedia-corpus-20-languages"


def arabic_letter_share(text):
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return 0.0
    return sum("\u0600" <= char <= "\u06ff" for char in letters) / len(letters)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Downloaded Kaggle ZIP archive")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--min-words", type=int, default=5)
    parser.add_argument("--min-arabic-share", type=float, default=0.90)
    args = parser.parse_args()
    with zipfile.ZipFile(args.archive) as archive:
        candidates = [name for name in archive.namelist() if name.endswith("indic_wikipedia_article_sample.csv")]
        if len(candidates) != 1:
            raise ValueError(f"Expected one article CSV in ZIP, found {len(candidates)}")
        with archive.open(candidates[0]) as source:
            reader = csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig", newline=""))
            if not {"language_code", "article_title", "url", "intro_text"}.issubset(reader.fieldnames or []):
                raise ValueError("Article CSV is missing required provenance/text columns")
            kashmiri = [row for row in reader if row.get("language_code") == "ks"]

    output, seen = [], set()
    excluded_short = excluded_script = excluded_duplicate = 0
    for row in kashmiri:
        text = " ".join((row.get("intro_text") or "").split())
        word_count = len(text.split())
        if word_count < args.min_words:
            excluded_short += 1
            continue
        script_share = arabic_letter_share(text)
        if script_share < args.min_arabic_share:
            excluded_script += 1
            continue
        key = text.casefold()
        if key in seen:
            excluded_duplicate += 1
            continue
        seen.add(key)
        output.append({
            "title": row["article_title"], "text": text, "wordCount": int(row.get("intro_word_count") or word_count),
            "persoArabicLetterShare": round(script_share, 4), "articleUrl": row["url"],
            "pageId": row.get("page_id"), "lastEditTimestamp": row.get("last_edit_timestamp"),
            "categories": row.get("categories", ""), "sourceDataset": DATASET,
            "sourceDatasetUrl": DATASET_URL, "datasetAttribution": "Mansi Aggarwal",
            "license": LICENSE, "use": "monolingual only; not parallel translation training"
        })
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / "articles.jsonl"
    target.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in output), encoding="utf-8")
    manifest = {
        "dataset": DATASET, "source": DATASET_URL, "attribution": "Mansi Aggarwal",
        "license": LICENSE, "underlyingContent": "Kashmiri Wikipedia articles; each row retains its article URL",
        "sourceKashmiriRows": len(kashmiri), "retainedRows": len(output),
        "retainedWords": sum(row["wordCount"] for row in output),
        "filters": {"minimumWords": args.min_words, "minimumPersoArabicLetterShare": args.min_arabic_share,
                    "deduplicateExactText": True},
        "excluded": {"tooShort": excluded_short, "scriptShare": excluded_script,
                     "duplicateText": excluded_duplicate},
        "trainingUse": "monolingual experimentation only; never treat as English-Kashmiri parallel pairs",
        "output": target.name,
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
