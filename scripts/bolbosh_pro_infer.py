#!/usr/bin/env python3
"""Bolbosh Pro inference, gentle studio mastering, and 4-way A/B evaluation.

Combines:
  1. Conservative Kashmiri short-vowel restoration (ONNX character tagger).
  2. Bolbosh Matcha-TTS acoustic synthesis (official or two-stage fine-tuned).
  3. NVIDIA BigVGAN v2 22kHz neural vocoder (zero-shot or GTA fine-tuned) or HiFi-GAN v1.
  4. Gentle edge silence trimming & -1.0 dBFS peak safety normalization.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from kashmiri_vowel_restorer import DEFAULT_MODEL_DIR, KashmiriVowelRestorer  # noqa: E402

SAMPLE_RATE = 22_050

# Fixed 6-sentence benchmark: 3 plain undiacritized + 3 fully diacritized Kashmiri sentences
# spanning both Male (422) and Female (423) studio voices.
BENCHMARK_SENTENCES: list[dict[str, Any]] = [
    {
        "id": "plain_01_greeting",
        "diacritized": False,
        "spk": 422,
        "text": "السلام علیکم، تہہ کتھ پاٹھ چھو؟",
        "gloss": "Hello, how are you?",
    },
    {
        "id": "plain_02_intro",
        "diacritized": False,
        "spk": 422,
        "text": "میون ناو چھ سمیر، بہ چھس پلوامہ پیٹھ۔",
        "gloss": "My name is Sameer, I am from Pulwama.",
    },
    {
        "id": "plain_03_language",
        "diacritized": False,
        "spk": 423,
        "text": "کوشر زبان چھ واریاہ خوبصورت تہ شیرین۔",
        "gloss": "Kashmiri language is very beautiful and sweet.",
    },
    {
        "id": "diac_04_greeting",
        "diacritized": True,
        "spk": 423,
        "text": "اَلسَلامُ عَلَیکُم۔ تُہۍ کِتھ پٲٹھۍ چھِو؟",
        "gloss": "Peace be upon you. How are you?",
    },
    {
        "id": "diac_05_wisdom",
        "diacritized": True,
        "spk": 422,
        "text": "عِلم چھُ سارِوٕے کھۄتہٕ بٔڑ دَولَتھ۔",
        "gloss": "Knowledge is the greatest wealth of all.",
    },
    {
        "id": "diac_06_clean_speech",
        "diacritized": True,
        "spk": 423,
        "text": "اَسہِ گَژھِ صاف تہٕ صحیح کٲشُر بولُن۔",
        "gloss": "We ought to speak clear and accurate Kashmiri.",
    },
]


def postprocess_waveform(
    wav: Any,
    sample_rate: int = SAMPLE_RATE,
    peak_ceiling: float = 0.891,
    lead_pad_ms: int = 40,
    tail_pad_ms: int = 80,
) -> Any:
    """Trim excessive leading/trailing silence and apply -1.0 dBFS peak safety."""
    import numpy as np

    arr = np.asarray(wav, dtype=np.float32).squeeze()
    if arr.ndim > 1:
        arr = arr.mean(axis=0)
    if arr.size == 0:
        return arr

    # Remove DC offset
    arr = arr - float(np.mean(arr))

    # Trim long leading/trailing silence below -45 dB relative to peak
    peak = float(np.max(np.abs(arr)))
    if peak > 1e-4:
        thresh = peak * (10.0 ** (-45.0 / 20.0))
        active = np.where(np.abs(arr) >= thresh)[0]
        if active.size > 0:
            lead = int((lead_pad_ms / 1000.0) * sample_rate)
            tail = int((tail_pad_ms / 1000.0) * sample_rate)
            start = max(0, int(active[0]) - lead)
            end = min(len(arr), int(active[-1]) + 1 + tail)
            arr = arr[start:end]

    peak_after = float(np.max(np.abs(arr)))
    if peak_after > peak_ceiling:
        arr = arr * (peak_ceiling / peak_after)
    return np.clip(arr, -1.0, 1.0).astype(np.float32)


def audio_metrics(wav: Any, sample_rate: int = SAMPLE_RATE) -> dict[str, Any]:
    import numpy as np

    arr = np.asarray(wav, dtype=np.float32).squeeze()
    peak = float(np.max(np.abs(arr))) if arr.size else 0.0
    rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
    clipped = int(np.sum(np.abs(arr) >= 0.999)) if arr.size else 0
    return {
        "seconds": round(len(arr) / float(sample_rate), 3),
        "sampleRate": sample_rate,
        "peak": round(peak, 5),
        "rms": round(rms, 5),
        "clippedSamples": clipped,
    }


def summarize_ab_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute per-arm aggregate duration, RTF, clipping, and UTMOS stats."""
    by_arm: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_arm.setdefault(str(row["arm"]), []).append(row)

    summary: dict[str, dict[str, Any]] = {}
    for arm, items in by_arm.items():
        rtfs = [x["rtf"] for x in items if isinstance(x.get("rtf"), (int, float))]
        utmos_scores = [x["utmos"] for x in items if isinstance(x.get("utmos"), (int, float))]
        summary[arm] = {
            "count": len(items),
            "totalSeconds": round(sum(x.get("seconds", 0.0) for x in items), 3),
            "meanRtf": round(sum(rtfs) / len(rtfs), 4) if rtfs else None,
            "totalClippedSamples": sum(int(x.get("clippedSamples", 0)) for x in items),
            "meanUtmos": round(sum(utmos_scores) / len(utmos_scores), 3) if utmos_scores else None,
        }
    return summary


def build_listening_gallery_html(
    report: dict[str, Any],
    sentences: list[dict[str, Any]],
) -> str:
    """Create a standalone HTML page for side-by-side listening comparison."""
    rows_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    arms: list[str] = []
    for item in report.get("samples", []):
        arm = str(item["arm"])
        if arm not in arms:
            arms.append(arm)
        rows_by_key[(str(item["sentenceId"]), arm)] = item

    summary_cards = []
    for arm in arms:
        stats = report.get("summary", {}).get(arm, {})
        utmos_text = f"UTMOS {stats['meanUtmos']}" if stats.get("meanUtmos") is not None else "Human review pending"
        rtf_text = f"RTF {stats['meanRtf']}" if stats.get("meanRtf") is not None else "RTF n/a"
        summary_cards.append(
            f"<div class='card'><h3>{html.escape(arm)}</h3>"
            f"<p>{stats.get('count', 0)} clips · {rtf_text} · {utmos_text} · "
            f"Clipped: {stats.get('totalClippedSamples', 0)}</p></div>"
        )

    table_rows = []
    for sent in sentences:
        sid = str(sent["id"])
        cells = [
            "<td>"
            f"<div class='ks' dir='rtl' lang='ks-Arab'>{html.escape(sent['text'])}</div>"
            f"<div class='meta'><code>{html.escape(sid)}</code> · spk {sent['spk']} · "
            f"{'diacritized' if sent.get('diacritized') else 'plain'} · {html.escape(sent.get('gloss', ''))}</div>"
            "</td>"
        ]
        for arm in arms:
            item = rows_by_key.get((sid, arm))
            if not item:
                cells.append("<td><em>not run</em></td>")
                continue
            rel = html.escape(item["relativePath"])
            proc = html.escape(item.get("modelInputText", ""))
            cells.append(
                "<td>"
                f"<audio controls preload='none' src='{rel}'></audio>"
                f"<div class='meta'>{item['seconds']}s · RTF {item['rtf']} · RMS {item['rms']}"
                + (f" · UTMOS {item['utmos']}" if item.get("utmos") is not None else "")
                + f"</div><div class='ks-small' dir='rtl'>{proc}</div></td>"
            )
        table_rows.append("<tr>" + "".join(cells) + "</tr>")

    header_cols = "".join(f"<th>{html.escape(arm)}</th>" for arm in arms)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Bolbosh Pro 4-Way Listening Evaluation</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 24px; background: #0f172a; color: #e2e8f0; }}
  h1, h2 {{ margin: 0 0 12px; }}
  .summary {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 16px 0 24px; }}
  .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 12px 14px; }}
  .card h3 {{ margin: 0 0 6px; font-size: 14px; color: #38bdf8; }}
  .card p {{ margin: 0; font-size: 13px; color: #cbd5e1; }}
  table {{ width: 100%; border-collapse: collapse; background: #1e293b; border-radius: 10px; overflow: hidden; }}
  th, td {{ border: 1px solid #334155; padding: 10px; vertical-align: top; text-align: left; }}
  th {{ background: #0b1220; font-size: 13px; }}
  audio {{ width: 210px; height: 34px; display: block; margin-bottom: 6px; }}
  .ks {{ font-size: 18px; line-height: 1.7; margin-bottom: 4px; }}
  .ks-small {{ font-size: 13px; color: #94a3b8; margin-top: 4px; }}
  .meta {{ font-size: 12px; color: #94a3b8; }}
</style>
</head>
<body>
  <h1>Bolbosh Pro — Side-by-Side Kashmiri TTS Evaluation</h1>
  <p class="meta">Attribution: Bolbosh (GAASH-Lab, MIT / CC BY 4.0) + BigVGAN v2 (NVIDIA, MIT) + Kashmiri Vowel Restorer (CC BY-SA 4.0 / Apache-2.0).</p>
  <div class="summary">{"".join(summary_cards)}</div>
  <table>
    <thead><tr><th>Benchmark Prompt</th>{header_cols}</tr></thead>
    <tbody>{"".join(table_rows)}</tbody>
  </table>
</body>
</html>
"""


def _load_matcha(bolbosh_repo: Path, ckpt_path: Path, device: Any):
    if str(bolbosh_repo) not in sys.path:
        sys.path.insert(0, str(bolbosh_repo))
    from matcha.models.matcha_tts import MatchaTTS

    return MatchaTTS.load_from_checkpoint(
        str(ckpt_path), map_location=device, weights_only=False
    ).eval()


def _load_hifigan_vocoder(bolbosh_repo: Path, ckpt_path: Path | None, device: Any):
    if str(bolbosh_repo) not in sys.path:
        sys.path.insert(0, str(bolbosh_repo))
    from matcha.cli import VOCODER_URLS, load_vocoder
    from matcha.utils.utils import assert_model_downloaded, get_user_data_dir

    if ckpt_path is None:
        save_dir = get_user_data_dir()
        ckpt_path = save_dir / "hifigan_univ_v1"
        assert_model_downloaded(ckpt_path, VOCODER_URLS["hifigan_univ_v1"])
    vocoder, denoiser = load_vocoder("hifigan_univ_v1", ckpt_path, device)
    return vocoder, denoiser


def _load_bigvgan_vocoder(
    bigvgan_repo: Path,
    ckpt_or_repo: str,
    config_path: Path | None,
    device: Any,
    use_cuda_kernel: bool = False,
):
    import json as _json
    import torch

    if str(bigvgan_repo) not in sys.path:
        sys.path.insert(0, str(bigvgan_repo))
    from bigvgan import BigVGAN
    from env import AttrDict

    candidate = Path(ckpt_or_repo)
    if candidate.is_file():
        cfg_file = config_path or (candidate.parent / "config.json")
        if not cfg_file.is_file():
            raise FileNotFoundError(
                f"BigVGAN config.json required alongside local checkpoint: {cfg_file}"
            )
        weights_file = candidate
    else:
        from huggingface_hub import hf_hub_download

        cfg_file = Path(hf_hub_download(repo_id=ckpt_or_repo, filename="config.json"))
        weights_file = Path(hf_hub_download(repo_id=ckpt_or_repo, filename="bigvgan_generator.pt"))

    h = AttrDict(_json.loads(cfg_file.read_text(encoding="utf-8")))
    model = BigVGAN(h, use_cuda_kernel=use_cuda_kernel).to(device)
    state = torch.load(weights_file, map_location=device, weights_only=False)
    state_dict = state["generator"] if "generator" in state else state
    try:
        model.load_state_dict(state_dict)
    except RuntimeError:
        model.remove_weight_norm()
        model.load_state_dict(state_dict)
    model.eval()
    try:
        model.remove_weight_norm()
    except ValueError:
        pass
    return model


def _load_utmos_scorer(device: Any):
    import torch

    predictor = torch.hub.load("tarepan/SpeechMOS:v1.2.0", "utmos22_strong", trust_repo=True)
    return predictor.to(device).eval()


def _score_utmos(predictor: Any, wav: Any, sample_rate: int, device: Any) -> float | None:
    if predictor is None:
        return None
    import torch

    try:
        wave_t = torch.from_numpy(wav).unsqueeze(0).to(device)
        with torch.inference_mode():
            score = predictor(wave_t, sample_rate)
        return round(float(score.squeeze().item()), 3)
    except Exception:
        return None


def synthesize_one(
    matcha_model: Any,
    vocoder_kind: str,
    vocoder_obj: Any,
    text: str,
    spk_id: int,
    steps: int,
    temperature: float,
    speaking_rate: float,
    device: Any,
    restorer: KashmiriVowelRestorer | None = None,
    preserve_existing_diacritics: bool = True,
    apply_postprocess: bool = True,
) -> tuple[Any, dict[str, Any]]:
    import torch
    from matcha.text import text_to_sequence
    from matcha.utils.utils import intersperse

    model_input_text = (
        restorer.restore(text, preserve_existing=preserve_existing_diacritics)
        if restorer is not None
        else text
    )
    seq, cleaned_text = text_to_sequence(model_input_text, ["basic_cleaners"])
    if not seq:
        raise ValueError(f"Empty token sequence for text: {model_input_text!r}")

    x = torch.tensor(intersperse(seq, 0), dtype=torch.long, device=device).unsqueeze(0)
    x_lengths = torch.tensor([x.shape[-1]], dtype=torch.long, device=device)
    spks = (
        torch.tensor([spk_id], dtype=torch.long, device=device)
        if getattr(matcha_model, "n_spks", 1) > 1
        else None
    )

    if device.type == "cuda":
        torch.cuda.synchronize()
    t0 = time.perf_counter()
    with torch.inference_mode():
        out = matcha_model.synthesise(
            x,
            x_lengths,
            n_timesteps=steps,
            temperature=temperature,
            spks=spks,
            length_scale=speaking_rate,
        )
        mel = out["mel"]
        if vocoder_kind == "hifigan_univ_v1":
            hifigan_gen, denoiser = vocoder_obj
            audio_t = hifigan_gen(mel).clamp(-1.0, 1.0)
            if denoiser is not None:
                audio_t = denoiser(audio_t.squeeze(0), strength=0.00025).squeeze()
        elif vocoder_kind == "bigvgan_v2":
            audio_t = vocoder_obj(mel).clamp(-1.0, 1.0).squeeze()
        else:
            raise ValueError(f"Unsupported vocoder kind: {vocoder_kind}")
        if device.type == "cuda":
            torch.cuda.synchronize()
    elapsed = time.perf_counter() - t0

    wav = audio_t.float().cpu().numpy()
    if apply_postprocess:
        wav = postprocess_waveform(wav, sample_rate=SAMPLE_RATE)

    metrics = audio_metrics(wav, SAMPLE_RATE)
    duration = max(metrics["seconds"], 1e-4)
    metrics["rtf"] = round(elapsed / duration, 4)
    metrics["elapsedSec"] = round(elapsed, 4)
    metrics["originalText"] = text
    metrics["modelInputText"] = model_input_text
    metrics["cleanedText"] = cleaned_text
    return wav, metrics


def run_ab_eval(args: argparse.Namespace, device: Any) -> dict[str, Any]:
    import soundfile as sf

    out_root = args.output_dir.resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    bolbosh_repo = args.bolbosh_repo.resolve()
    bigvgan_repo = args.bigvgan_repo.resolve()

    restorer = None
    if args.restore_vowels and args.restorer_dir.is_dir():
        restorer = KashmiriVowelRestorer(args.restorer_dir)

    utmos_scorer = None
    if args.compute_utmos:
        try:
            utmos_scorer = _load_utmos_scorer(device)
        except Exception as exc:
            print(f"[warn] UTMOS unavailable: {exc}")

    arms: list[dict[str, Any]] = []
    if args.official_ckpt and args.official_ckpt.is_file():
        arms.append(
            {
                "name": "01_stock_hifigan",
                "ckpt": args.official_ckpt,
                "vocoder": "hifigan_univ_v1",
                "bigvgan_ckpt": None,
                "bigvgan_cfg": None,
                "steps": 10,
                "temperature": 0.667,
                "restorer": None,
                "postprocess": False,
            }
        )
        arms.append(
            {
                "name": "02_official_bigvgan_zeroshot",
                "ckpt": args.official_ckpt,
                "vocoder": "bigvgan_v2",
                "bigvgan_ckpt": args.bigvgan_ckpt,
                "bigvgan_cfg": args.bigvgan_config,
                "steps": args.steps,
                "temperature": args.temperature,
                "restorer": restorer,
                "postprocess": not args.no_postprocess,
            }
        )
    if args.pro_ckpt and args.pro_ckpt.is_file():
        arms.append(
            {
                "name": "03_bolbosh_pro_bigvgan_zeroshot",
                "ckpt": args.pro_ckpt,
                "vocoder": "bigvgan_v2",
                "bigvgan_ckpt": args.bigvgan_ckpt,
                "bigvgan_cfg": args.bigvgan_config,
                "steps": args.steps,
                "temperature": args.temperature,
                "restorer": restorer,
                "postprocess": not args.no_postprocess,
            }
        )
        if args.bigvgan_gta_ckpt and Path(args.bigvgan_gta_ckpt).is_file():
            arms.append(
                {
                    "name": "04_bolbosh_pro_bigvgan_gta",
                    "ckpt": args.pro_ckpt,
                    "vocoder": "bigvgan_v2",
                    "bigvgan_ckpt": str(args.bigvgan_gta_ckpt),
                    "bigvgan_cfg": args.bigvgan_gta_config,
                    "steps": args.steps,
                    "temperature": args.temperature,
                    "restorer": restorer,
                    "postprocess": not args.no_postprocess,
                }
            )
    if not arms and args.matcha_ckpt and args.matcha_ckpt.is_file():
        arms.append(
            {
                "name": "custom_eval",
                "ckpt": args.matcha_ckpt,
                "vocoder": args.vocoder,
                "bigvgan_ckpt": args.bigvgan_ckpt,
                "bigvgan_cfg": args.bigvgan_config,
                "steps": args.steps,
                "temperature": args.temperature,
                "restorer": restorer,
                "postprocess": not args.no_postprocess,
            }
        )
    if not arms:
        raise SystemExit("No valid checkpoints supplied for --ab-eval")

    matcha_cache: dict[Path, Any] = {}
    vocoder_cache: dict[tuple[str, str], Any] = {}
    samples: list[dict[str, Any]] = []

    for arm in arms:
        arm_dir = out_root / arm["name"]
        arm_dir.mkdir(parents=True, exist_ok=True)
        ckpt = arm["ckpt"]
        if ckpt not in matcha_cache:
            matcha_cache[ckpt] = _load_matcha(bolbosh_repo, ckpt, device)
        matcha_model = matcha_cache[ckpt]

        v_key = (arm["vocoder"], str(arm["bigvgan_ckpt"] or args.hifigan_ckpt or "default"))
        if v_key not in vocoder_cache:
            if arm["vocoder"] == "hifigan_univ_v1":
                vocoder_cache[v_key] = _load_hifigan_vocoder(
                    bolbosh_repo, args.hifigan_ckpt, device
                )
            else:
                vocoder_cache[v_key] = _load_bigvgan_vocoder(
                    bigvgan_repo,
                    str(arm["bigvgan_ckpt"]),
                    arm["bigvgan_cfg"],
                    device,
                    use_cuda_kernel=args.use_cuda_kernel,
                )
        vocoder_obj = vocoder_cache[v_key]

        for sent in BENCHMARK_SENTENCES:
            wav, meta = synthesize_one(
                matcha_model=matcha_model,
                vocoder_kind=arm["vocoder"],
                vocoder_obj=vocoder_obj,
                text=sent["text"],
                spk_id=int(args.spk if args.force_spk else sent["spk"]),
                steps=arm["steps"],
                temperature=arm["temperature"],
                speaking_rate=args.speaking_rate,
                device=device,
                restorer=arm["restorer"],
                preserve_existing_diacritics=not args.overwrite_existing_diacritics,
                apply_postprocess=arm["postprocess"],
            )
            wav_name = f"{sent['id']}.wav"
            wav_path = arm_dir / wav_name
            sf.write(wav_path, wav, SAMPLE_RATE, subtype="PCM_16")
            utmos = _score_utmos(utmos_scorer, wav, SAMPLE_RATE, device)
            samples.append(
                {
                    "arm": arm["name"],
                    "sentenceId": sent["id"],
                    "spk": int(args.spk if args.force_spk else sent["spk"]),
                    "diacritized": sent["diacritized"],
                    "relativePath": f"{arm['name']}/{wav_name}",
                    "utmos": utmos,
                    **meta,
                }
            )
            print(
                f"[{arm['name']}] {sent['id']}: {meta['seconds']}s RTF={meta['rtf']}"
                + (f" UTMOS={utmos}" if utmos is not None else "")
            )

    report = {
        "benchmarkCount": len(BENCHMARK_SENTENCES),
        "arms": [a["name"] for a in arms],
        "summary": summarize_ab_report(samples),
        "samples": samples,
        "decision": "Human native-speaker listening review required before production deployment",
    }
    (out_root / "ab-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_root / "listening-gallery.html").write_text(
        build_listening_gallery_html(report, BENCHMARK_SENTENCES), encoding="utf-8"
    )
    print(json.dumps(report["summary"], indent=2))
    return report


def run_single_or_file(args: argparse.Namespace, device: Any) -> None:
    import soundfile as sf

    if not args.matcha_ckpt or not args.matcha_ckpt.is_file():
        raise SystemExit("--matcha-ckpt is required when not running --ab-eval")
    texts: list[str] = []
    if args.text:
        texts = [args.text]
    elif args.text_file and args.text_file.is_file():
        texts = [ln.strip() for ln in args.text_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    else:
        raise SystemExit("Provide --text or --text-file")

    out_dir = args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bolbosh_repo = args.bolbosh_repo.resolve()
    bigvgan_repo = args.bigvgan_repo.resolve()

    restorer = (
        KashmiriVowelRestorer(args.restorer_dir)
        if args.restore_vowels and args.restorer_dir.is_dir()
        else None
    )
    matcha_model = _load_matcha(bolbosh_repo, args.matcha_ckpt, device)
    if args.vocoder == "hifigan_univ_v1":
        vocoder_obj = _load_hifigan_vocoder(bolbosh_repo, args.hifigan_ckpt, device)
    else:
        vocoder_obj = _load_bigvgan_vocoder(
            bigvgan_repo,
            args.bigvgan_ckpt,
            args.bigvgan_config,
            device,
            use_cuda_kernel=args.use_cuda_kernel,
        )

    manifest = []
    for idx, text in enumerate(texts, 1):
        wav, meta = synthesize_one(
            matcha_model=matcha_model,
            vocoder_kind=args.vocoder,
            vocoder_obj=vocoder_obj,
            text=text,
            spk_id=args.spk,
            steps=args.steps,
            temperature=args.temperature,
            speaking_rate=args.speaking_rate,
            device=device,
            restorer=restorer,
            preserve_existing_diacritics=not args.overwrite_existing_diacritics,
            apply_postprocess=not args.no_postprocess,
        )
        wav_path = out_dir / f"utterance_{idx:03d}.wav"
        sf.write(wav_path, wav, SAMPLE_RATE, subtype="PCM_16")
        manifest.append({"file": str(wav_path), **meta})
        print(f"[ok] {wav_path} ({meta['seconds']}s, RTF={meta['rtf']})")
    (out_dir / "synthesis-report.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bolbosh-repo", type=Path, default=Path("/content/Bolbosh"))
    parser.add_argument("--bigvgan-repo", type=Path, default=Path("/content/BigVGAN"))
    parser.add_argument("--matcha-ckpt", type=Path, default=None)
    parser.add_argument("--official-ckpt", type=Path, default=None)
    parser.add_argument("--pro-ckpt", type=Path, default=None)
    parser.add_argument("--vocoder", choices=("bigvgan_v2", "hifigan_univ_v1"), default="bigvgan_v2")
    parser.add_argument(
        "--bigvgan-ckpt",
        default="nvidia/bigvgan_v2_22khz_80band_fmax8k_256x",
        help="Hugging Face repo ID or local BigVGAN generator .pt path",
    )
    parser.add_argument("--bigvgan-config", type=Path, default=None)
    parser.add_argument("--bigvgan-gta-ckpt", type=Path, default=None)
    parser.add_argument("--bigvgan-gta-config", type=Path, default=None)
    parser.add_argument("--hifigan-ckpt", type=Path, default=None)
    parser.add_argument("--restorer-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--restore-vowels", dest="restore_vowels", action="store_true")
    parser.add_argument("--no-restore-vowels", dest="restore_vowels", action="store_false")
    parser.set_defaults(restore_vowels=True)
    parser.add_argument("--overwrite-existing-diacritics", action="store_true")
    parser.add_argument("--spk", type=int, default=422)
    parser.add_argument("--force-spk", action="store_true", help="Override per-prompt speaker in --ab-eval")
    parser.add_argument("--steps", type=int, default=24)
    parser.add_argument("--temperature", type=float, default=0.667)
    parser.add_argument("--speaking-rate", type=float, default=1.0)
    parser.add_argument("--use-cuda-kernel", action="store_true")
    parser.add_argument("--no-postprocess", action="store_true")
    parser.add_argument("--compute-utmos", action="store_true")
    parser.add_argument("--ab-eval", action="store_true")
    parser.add_argument("--text", default="")
    parser.add_argument("--text-file", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=Path("/content/bolbosh-pro-eval"))
    parser.add_argument("--device", default="")
    args = parser.parse_args()

    import torch

    device = torch.device(args.device or ("cuda" if torch.cuda.is_available() else "cpu"))
    if args.ab_eval:
        run_ab_eval(args, device)
    else:
        run_single_or_file(args, device)


if __name__ == "__main__":
    main()
