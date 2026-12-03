#!/usr/bin/env python3
"""Create an attributed, decontaminated English–Kashmiri evaluation set from UD Kashmiri-Zaan."""
import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "training-data/ud-kashmiri-zaan/ks_zaan-ud-test.conllu"
OUTPUT = ROOT / "training-data/ud-kashmiri-zaan/evaluation.jsonl"
LICENSE = "CC BY-SA 4.0"
SOURCE_URL = "https://github.com/UniversalDependencies/UD_Kashmiri-Zaan/tree/064e9a065f6de45e5a21295910458d62c7e60016"


def norm(value):
    return " ".join(value.casefold().split())


def read_training(path):
    if not path.exists():
        return set(), set()
    english, kashmiri = set(), set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        en = row.get("english", row.get("source", ""))
        ks = row.get("kashmiri", row.get("target", ""))
        if en:
            english.add(norm(en))
        if ks:
            kashmiri.add(norm(ks))
    return english, kashmiri


def extract(path):
    records = []
    for block in path.read_text(encoding="utf-8").strip().split("\n\n"):
        comments = {}
        for line in block.splitlines():
            if line.startswith("# ") and " = " in line:
                key, value = line[2:].split(" = ", 1)
                comments[key] = value
        if comments.get("text") and comments.get("translation"):
            records.append({"id": comments.get("sent_id"), "english": comments["translation"],
                            "kashmiri": comments["text"], "transliteration": comments.get("translit"),
                            "source": "Universal Dependencies Kashmiri-Zaan",
                            "sourceUrl": SOURCE_URL, "license": LICENSE,
                            "sourceSentenceId": comments.get("sent_id"),
                            "referenceStatus": "UD-provided English translation; not reviewed by Cipher owner",
                            "split": "evaluation-only"})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--training-jsonl", type=Path, action="append", default=[])
    parser.add_argument("--training-bpcc", type=Path, default=ROOT / "source-data/bpcc-seed-latest/kas_Arab.tsv")
    args = parser.parse_args()
    training = args.training_jsonl or [
        ROOT / "training-data/approved-parallel.jsonl",
        ROOT / "training-data/hadith-corrections/approved-passages.jsonl",
        ROOT / "training-data/opus-en-ks/train-silver.jsonl",
        ROOT / "training-data/prepared-parallel/train.jsonl",
        ROOT / "training-data/combined-parallel.jsonl",
    ]
    seen_en, seen_ks = set(), set()
    for path in training:
        en, ks = read_training(path)
        seen_en |= en
        seen_ks |= ks
    if args.training_bpcc.exists():
        with args.training_bpcc.open(encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source, delimiter="\t"):
                if row.get("src_lang") == "eng_Latn" and row.get("tgt_lang") == "kas_Arab":
                    if row.get("src"):
                        seen_en.add(norm(row["src"]))
                    if row.get("tgt"):
                        seen_ks.add(norm(row["tgt"]))
    source_records = extract(args.source)
    output, excluded = [], []
    for row in source_records:
        if norm(row["english"]) in seen_en or norm(row["kashmiri"]) in seen_ks:
            excluded.append(row["id"])
        else:
            output.append(row)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in output), encoding="utf-8")
    report = {"source": SOURCE_URL, "license": LICENSE, "sourceRows": len(source_records),
              "evaluationRows": len(output), "excludedTrainingOverlap": excluded,
              "trainingFilesChecked": [str(path) for path in training if path.exists()],
              "trainingBpccChecked": str(args.training_bpcc) if args.training_bpcc.exists() else None,
              "trainingUse": False, "note": "Evaluation-only. Review Kashmiri quality before reporting model scores; do not train on this file."}
    (args.output.parent / "evaluation-manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
