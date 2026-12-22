#!/usr/bin/env python3
"""Synthetic Perso-Arabic Kashmiri (ks-Arab) OCR dataset generator.

Uses Pillow with Raqm / HarfBuzz / FriBidi RTL shaping to render clean, augmented
single-line document strips + ground-truth JSONL from strictly pure Perso-Arabic
Kashmiri text (`data/uqab_11/hf_perso_arabic/data/sft_gold.jsonl` or `cpt.jsonl`).

Ready to feed into VLM OCR fine-tuning (`Qwen2.5-VL`, `Qwen3-VL`, `GOT-OCR`).
Auto-prefers Nastaliq fonts (`NotoNastaliqUrdu`, `JameelNooriNastaleeq`, etc.) when
available; otherwise uses system Arabic-capable fonts (`FreeSerif`, `DejaVuSans`)
and records the exact font/style in `manifest.jsonl` for transparency.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import re
import sys
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.kashmiri_qa.normalize import canonicalize_kashmiri
from scripts.kashmiri_qa.scorer import compute_diacritic_density

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC = REPO_ROOT / "data" / "uqab_11" / "hf_perso_arabic" / "data" / "cpt.jsonl"
DEFAULT_OUT = REPO_ROOT / "data" / "uqab_11" / "synthetic_ocr_ks_arab"

_DEV_SHRD_RE = re.compile(r"[\u0900-\u097f\U00011180-\U000111df\U00011b60-\U00011b67]")
_ARAB_RE = re.compile(r"[\u0600-\u06ff]")

CANDIDATE_FONTS = [
    # Nastaliq fonts first if installed on machine / Modal image
    "/usr/share/fonts/truetype/noto/NotoNastaliqUrdu-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoNastaliqUrdu-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
    str(REPO_ROOT / "assets" / "fonts" / "NotoNastaliqUrdu-Regular.ttf"),
    # System Arabic-capable fallback fonts
    "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def discover_fonts(explicit_font: Path | None = None) -> list[Path]:
    if explicit_font is not None:
        if not explicit_font.exists():
            raise FileNotFoundError(f"Font not found: {explicit_font}")
        return [explicit_font]
    found = [Path(p) for p in CANDIDATE_FONTS if Path(p).exists()]
    if not found:
        raise RuntimeError("No Arabic-capable .ttf/.otf font found.")
    # Prefer Nastaliq fonts exclusively if any are installed
    nastaliq = [p for p in found if "nastaliq" in p.name.lower() or "nastaleeq" in p.name.lower()]
    return nastaliq if nastaliq else found


def _collect_lines(src_path: Path, max_words: int = 12, min_words: int = 3) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    with src_path.open("r", encoding="utf-8") as f:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            obj = json.loads(raw)
            if "text" in obj:
                text = str(obj["text"])
            elif "messages" in obj:
                text = " ".join(m["content"] for m in obj["messages"] if m["role"] == "assistant")
            else:
                continue
            if _DEV_SHRD_RE.search(text) or not _ARAB_RE.search(text):
                continue
            for sent in re.split(r"[۔?!\n]+", text):
                s = canonicalize_kashmiri(sent.strip())["normalized"]
                if not s or _DEV_SHRD_RE.search(s):
                    continue
                words = s.split()
                if not (min_words <= len(words) <= max_words):
                    continue
                if s in seen:
                    continue
                if compute_diacritic_density(s)["marks_per_word"] < 0.7:
                    continue
                seen.add(s)
                lines.append(s)
    return lines


def _render_line(
    text: str,
    font_path: Path,
    font_size: int,
    rng: random.Random,
    augment: bool = True,
) -> tuple[Image.Image, str]:
    font = ImageFont.truetype(str(font_path), font_size)
    # Measure shaped RTL bounding box via Raqm/HarfBuzz
    dummy = Image.new("L", (16, 16), 255)
    ddraw = ImageDraw.Draw(dummy)
    bbox = ddraw.textbbox((0, 0), text, font=font, direction="rtl", language="ks")
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])
    pad_x = rng.randint(18, 34) if augment else 24
    pad_y = rng.randint(14, 24) if augment else 18

    bg_val = rng.randint(236, 255) if augment else 255
    fg_val = rng.randint(8, 38) if augment else 12
    img = Image.new("RGB", (tw + pad_x * 2, th + pad_y * 2), (bg_val, bg_val - rng.randint(0, 8) if augment else bg_val, bg_val - rng.randint(0, 14) if augment else bg_val))
    draw = ImageDraw.Draw(img)
    draw.text((pad_x - bbox[0], pad_y - bbox[1]), text, font=font, fill=(fg_val, fg_val, fg_val), direction="rtl", language="ks")

    aug_tags: list[str] = ["clean"]
    if augment:
        aug_tags = []
        # Small scan skew
        if rng.random() < 0.45:
            angle = rng.uniform(-1.5, 1.5)
            img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(bg_val, bg_val, bg_val))
            aug_tags.append("skew")
        # Mild paper blur
        if rng.random() < 0.30:
            img = img.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.3, 0.75)))
            aug_tags.append("blur")
        if not aug_tags:
            aug_tags.append("paper_tone")
    return img, "+".join(aug_tags)


def generate_dataset(
    src_path: Path = DEFAULT_SRC,
    out_dir: Path = DEFAULT_OUT,
    count: int = 200,
    seed: int = 2611,
    explicit_font: Path | None = None,
    augment: bool = True,
) -> dict[str, Any]:
    if not features.check("raqm"):
        raise RuntimeError("Pillow Raqm/HarfBuzz support is required for accurate Arabic/Kashmiri RTL shaping.")
    fonts = discover_fonts(explicit_font)
    candidates = _collect_lines(src_path)
    if not candidates:
        raise RuntimeError(f"No suitable pure Perso-Arabic Kashmiri lines found in {src_path}")

    rng = random.Random(seed)
    rng.shuffle(candidates)
    selected = candidates[:count]

    img_dir = out_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    manifest_rows: list[dict[str, Any]] = []
    for i, text in enumerate(selected):
        font_path = rng.choice(fonts)
        font_size = rng.choice([28, 32, 36, 40])
        img, aug_tag = _render_line(text, font_path, font_size, rng, augment=augment)
        rel_img = f"images/ks_{i:05d}.png"
        img.save(out_dir / rel_img, format="PNG")
        dens = compute_diacritic_density(text)
        manifest_rows.append({
            "id": f"ks-ocr-{i:05d}",
            "image": rel_img,
            "text": text,
            "script": "ks-Arab",
            "font": font_path.name,
            "font_style": "nastaliq" if ("nastaliq" in font_path.name.lower() or "nastaleeq" in font_path.name.lower()) else "naskh_system",
            "font_size": font_size,
            "width": img.width,
            "height": img.height,
            "marks_per_word": dens["marks_per_word"],
            "word_count": dens["arabic_words"],
            "augmentation": aug_tag,
        })

    manifest_path = out_dir / "manifest.jsonl"
    manifest_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in manifest_rows) + "\n", encoding="utf-8")
    summary = {
        "out_dir": str(out_dir),
        "generated_images": len(manifest_rows),
        "fonts_used": sorted({r["font"] for r in manifest_rows}),
        "font_styles": sorted({r["font_style"] for r in manifest_rows}),
        "raqm_harfbuzz": True,
        "devanagari_hits": 0,
        "source": str(src_path),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--seed", type=int, default=2611)
    parser.add_argument("--font", type=Path, default=None)
    parser.add_argument("--no-augment", action="store_true")
    args = parser.parse_args()
    generate_dataset(src_path=args.src, out_dir=args.out_dir, count=args.count, seed=args.seed, explicit_font=args.font, augment=not args.no_augment)


if __name__ == "__main__":
    main()
