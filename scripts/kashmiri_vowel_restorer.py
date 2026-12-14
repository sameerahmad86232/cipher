#!/usr/bin/env python3
"""Conservative Kashmiri short-vowel restorer wrapper for Bolbosh Pro TTS.

Uses the fine-tuned ONNX character tagger in
`public/models/kashmiri-diacritic-restorer/` to restore missing kasra (ِ),
damma (ُ), and fatha (َ) on undiacritized Kashmiri text while preserving
user-authored diacritics by default.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Iterable

MARKS: tuple[str, ...] = ("", "\u0650", "\u064f", "\u064e")
REMOVABLE_MARKS: set[str] = {"\u0650", "\u064f", "\u064e"}
EXISTING_VOWEL_MARKS: set[str] = set(
    "\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0654\u0655\u0656\u0657\u065a\u065b\u065f\u0670"
)
ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
ARABIC_SEGMENT_RE = re.compile(
    r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\s]+|[^\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\s]+"
)

DEFAULT_MODEL_DIR = (
    Path(__file__).resolve().parents[1] / "public" / "models" / "kashmiri-diacritic-restorer"
)


def has_arabic_script(text: str) -> bool:
    return bool(ARABIC_CHAR_RE.search(text))


def split_arabic_segments(text: str) -> list[str]:
    """Split text into contiguous Arabic-script+whitespace runs and non-Arabic runs."""
    if not text:
        return []
    return ARABIC_SEGMENT_RE.findall(text) or [text]


def split_into_chunks(text: str, max_length: int) -> list[str]:
    """Split text into chunks up to max_length, breaking on whitespace when possible."""
    if max_length <= 0:
        raise ValueError("max_length must be positive")
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + max_length, n)
        if end < n:
            boundary = end
            while boundary > start and not text[boundary - 1].isspace():
                boundary -= 1
            if boundary > start:
                end = boundary
        chunks.append(text[start:end])
        start = end
    return chunks


def strip_removable_with_map(text: str) -> tuple[str, list[str]]:
    """Remove kasra/damma/fatha for model input while recording where each mark sat.

    Returns `(base_text, existing_marks)` where `existing_marks[i]` contains the
    removable mark(s) originally attached directly after `base_text[i]`.
    """
    base_chars: list[str] = []
    existing_marks: list[str] = []
    for ch in text:
        if ch in REMOVABLE_MARKS:
            if existing_marks and not base_chars[-1].isspace():
                existing_marks[-1] += ch
            continue
        base_chars.append(ch)
        existing_marks.append("")
    return "".join(base_chars), existing_marks


def apply_predictions(
    base_chars: Iterable[str],
    pred_ids: Iterable[int],
    existing_marks: list[str] | None = None,
    preserve_existing: bool = True,
) -> str:
    """Reconstruct text from base characters and predicted mark IDs."""
    chars = list(base_chars)
    preds = list(pred_ids)
    if len(chars) != len(preds):
        raise ValueError(f"Character/prediction length mismatch: {len(chars)} vs {len(preds)}")
    if existing_marks is not None and len(existing_marks) != len(chars):
        raise ValueError(
            f"Character/existing_marks length mismatch: {len(chars)} vs {len(existing_marks)}"
        )

    out: list[str] = []
    n = len(chars)
    for i, ch in enumerate(chars):
        out.append(ch)
        if ch.isspace():
            continue
        existing = existing_marks[i] if existing_marks is not None else ""
        if preserve_existing and existing:
            out.append(existing)
            continue
        if preserve_existing and i + 1 < n and chars[i + 1] in EXISTING_VOWEL_MARKS:
            # Already followed by a non-removable mark (e.g., ٕ, ٖ, ٗ, ْ, ّ, ٔ, ٰ).
            continue
        mark_id = preds[i]
        if 0 < mark_id < len(MARKS):
            out.append(MARKS[mark_id])
    return "".join(out)


class KashmiriVowelRestorer:
    """ONNX wrapper for the fine-tuned Kashmiri short-vowel character tagger."""

    def __init__(self, model_dir: Path | str = DEFAULT_MODEL_DIR) -> None:
        self.model_dir = Path(model_dir)
        info_path = self.model_dir / "model-info.json"
        onnx_path = self.model_dir / "restorer_finetuned.onnx"
        if not info_path.is_file():
            raise FileNotFoundError(f"Restorer model info not found: {info_path}")
        if not onnx_path.is_file():
            raise FileNotFoundError(f"Restorer ONNX model not found: {onnx_path}")

        self.info = json.loads(info_path.read_text(encoding="utf-8"))
        self.max_len = int(self.info["config"]["max_len"])
        self.vocab: dict[str, int] = {
            ch: idx + 2 for idx, ch in enumerate(self.info["vocab"])
        }

        import onnxruntime as ort  # lazy import so pure helpers stay dependency-free

        self.session = ort.InferenceSession(
            str(onnx_path),
            providers=["CPUExecutionProvider"],
        )

    def _predict_chunk(self, chunk: str) -> list[int]:
        import numpy as np

        if not chunk:
            return []
        ids = np.zeros((1, self.max_len), dtype=np.int64)
        limit = min(len(chunk), self.max_len)
        for i in range(limit):
            ids[0, i] = self.vocab.get(chunk[i], 1)
        (logits,) = self.session.run(["logits"], {"input_ids": ids})
        # logits shape: [1, max_len, 4]
        pred_ids = np.argmax(logits[0, :limit, :], axis=-1)
        return [int(x) for x in pred_ids]

    def restore(self, text: str, preserve_existing: bool = True) -> str:
        """Restore missing Kashmiri short vowels (kasra, damma, fatha) in `text`."""
        if not isinstance(text, str):
            raise TypeError("KashmiriVowelRestorer.restore expects a string")
        if not text.strip() or not has_arabic_script(text):
            return text

        normalized = unicodedata.normalize("NFC", text)
        rebuilt: list[str] = []
        for segment in split_arabic_segments(normalized):
            if not has_arabic_script(segment):
                rebuilt.append(segment)
                continue
            base_text, existing_marks = strip_removable_with_map(segment)
            if not base_text:
                rebuilt.append(segment)
                continue
            offset = 0
            for piece in split_into_chunks(base_text, self.max_len):
                piece_len = len(piece)
                piece_existing = existing_marks[offset : offset + piece_len]
                preds = self._predict_chunk(piece)
                rebuilt.append(
                    apply_predictions(
                        piece,
                        preds,
                        existing_marks=piece_existing,
                        preserve_existing=preserve_existing,
                    )
                )
                offset += piece_len
        return unicodedata.normalize("NFC", "".join(rebuilt))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", required=True, help="Kashmiri text to restore")
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=DEFAULT_MODEL_DIR,
        help="Directory containing restorer_finetuned.onnx and model-info.json",
    )
    parser.add_argument(
        "--overwrite-existing",
        action="store_true",
        help="Re-predict all kasra/damma/fatha marks instead of keeping existing ones",
    )
    args = parser.parse_args()

    restorer = KashmiriVowelRestorer(args.model_dir)
    restored = restorer.restore(args.text, preserve_existing=not args.overwrite_existing)
    print(
        json.dumps(
            {
                "input": args.text,
                "restored": restored,
                "preserveExisting": not args.overwrite_existing,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
