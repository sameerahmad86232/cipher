#!/usr/bin/env python3
"""Zero-dependency Kaggle API runner using stdlib urllib + KAGGLE_API_TOKEN.

Supports pushing notebook/script kernels, checking status, reading parsed
execution logs/files, and polling until completion. Never logs or prints tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

API_BASE = "https://www.kaggle.com/api/v1"


def _get_token() -> str:
    token = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    if not token:
        raise SystemExit("KAGGLE_API_TOKEN environment variable is not set")
    return token


def flatten_notebook_payload(notebook_json: dict[str, Any]) -> str:
    """Flatten cell source arrays into strings and clear code cell outputs."""
    data = json.loads(json.dumps(notebook_json))
    for cell in data.get("cells", []):
        if cell.get("cell_type") == "code" and "outputs" in cell:
            cell["outputs"] = []
        if isinstance(cell.get("source"), list):
            cell["source"] = "".join(cell["source"])
    return json.dumps(data)


def build_push_payload(kernel_dir: Path, no_run: bool = False) -> dict[str, Any]:
    """Read kernel-metadata.json + code_file and build Kaggle /kernels/push JSON."""
    folder = kernel_dir.resolve()
    meta_path = folder / "kernel-metadata.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"Metadata file not found: {meta_path}")
    meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))

    slug = str(meta.get("id") or meta.get("slug") or "").strip()
    title = str(meta.get("title") or "").strip()
    code_rel = str(meta.get("code_file") or "").strip()
    if "/" not in slug:
        raise ValueError(f"Expected 'username/kernel-slug' in id, got: {slug!r}")
    if len(title) < 5:
        raise ValueError(f"Title must be at least 5 characters, got: {title!r}")
    if not code_rel:
        raise ValueError("code_file must be specified in kernel-metadata.json")

    code_path = folder / code_rel
    if not code_path.is_file():
        raise FileNotFoundError(f"Kernel code_file not found: {code_path}")
    script_body = code_path.read_text(encoding="utf-8")

    kernel_type = str(meta.get("kernel_type") or "notebook").strip()
    if kernel_type == "notebook":
        script_body = flatten_notebook_payload(json.loads(script_body))

    payload: dict[str, Any] = {
        "slug": slug,
        "newTitle": title,
        "text": script_body,
        "language": str(meta.get("language") or "python"),
        "kernelType": kernel_type,
        "isPrivate": bool(meta.get("is_private", True)),
        "enableGpu": bool(meta.get("enable_gpu", False)),
        "enableTpu": bool(meta.get("enable_tpu", False)),
        "enableInternet": bool(meta.get("enable_internet", True)),
        "datasetDataSources": list(meta.get("dataset_sources", [])),
        "competitionDataSources": list(meta.get("competition_sources", [])),
        "kernelDataSources": list(meta.get("kernel_sources", [])),
        "modelDataSources": list(meta.get("model_sources", [])),
        "categoryIds": list(meta.get("keywords", [])),
    }
    if meta.get("docker_image_pinning_type") is not None:
        payload["dockerImagePinningType"] = meta["docker_image_pinning_type"]
    if meta.get("machine_shape") is not None:
        payload["machineShape"] = meta["machine_shape"]
    if no_run:
        payload["kernelExecutionType"] = "QUICK_SAVE"
    return payload


def parse_user_slug(ref: str) -> tuple[str, str]:
    parts = [p.strip() for p in ref.strip("/").split("/") if p.strip()]
    if len(parts) != 2:
        raise ValueError(f"Expected '<username>/<kernel-slug>', got: {ref!r}")
    return parts[0], parts[1]


def parse_kaggle_log(log_nullable: str | None) -> list[str]:
    """Parse Kaggle's JSON-lines logNullable string into readable lines."""
    if not log_nullable:
        return []
    raw = str(log_nullable).strip()
    if not raw:
        return []
    lines: list[str] = []
    if raw.startswith("["):
        try:
            entries = json.loads(raw)
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict):
                        stream = entry.get("stream_name", "out")
                        data = str(entry.get("data", "")).rstrip("\r\n")
                        for sub in data.splitlines() or [""]:
                            lines.append(f"[{stream}] {sub}")
                    else:
                        lines.append(str(entry))
                return lines
        except json.JSONDecodeError:
            pass

    for raw_line in raw.splitlines():
        item = raw_line.strip()
        if not item:
            continue
        try:
            entry = json.loads(item)
            if isinstance(entry, dict) and "data" in entry:
                stream = entry.get("stream_name", "out")
                data = str(entry.get("data", "")).rstrip("\r\n")
                for sub in data.splitlines() or [""]:
                    lines.append(f"[{stream}] {sub}")
                continue
        except json.JSONDecodeError:
            pass
        lines.append(raw_line)
    return lines


def _api_request(path: str, method: str = "GET", body: dict[str, Any] | None = None) -> dict[str, Any]:
    token = _get_token()
    url = f"{API_BASE}{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            return json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")[:1500]
        raise RuntimeError(f"Kaggle API HTTP {exc.code} on {path}: {err_text}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Kaggle API network error on {path}: {exc.reason}") from None


def get_status(user: str, slug: str) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"userName": user, "kernelSlug": slug})
    return _api_request(f"/kernels/status?{qs}")


def get_output(user: str, slug: str) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"userName": user, "kernelSlug": slug})
    return _api_request(f"/kernels/output?{qs}")


def cmd_push(args: argparse.Namespace) -> int:
    payload = build_push_payload(Path(args.kernel_dir), no_run=args.no_run)
    resp = _api_request("/kernels/push", method="POST", body=payload)
    print(json.dumps(resp, indent=2))
    if resp.get("error"):
        return 1
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    user, slug = parse_user_slug(args.ref)
    resp = get_status(user, slug)
    print(json.dumps(resp, indent=2))
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    user, slug = parse_user_slug(args.ref)
    resp = get_output(user, slug)
    lines = parse_kaggle_log(resp.get("logNullable") or resp.get("log"))
    if args.tail > 0 and len(lines) > args.tail:
        lines = lines[-args.tail :]
    for line in lines:
        print(line)
    files = resp.get("files") or []
    print(f"--- OUTPUT FILES ({len(files)}) ---")
    for item in files:
        if isinstance(item, dict):
            print(f"  - {item.get('fileName') or item.get('name')} ({item.get('totalBytes', '?')} bytes)")
        else:
            print(f"  - {item}")
    return 0


def cmd_wait(args: argparse.Namespace) -> int:
    user, slug = parse_user_slug(args.ref)
    deadline = time.monotonic() + args.timeout
    last_status = None
    consecutive_errors = 0

    while True:
        try:
            st = get_status(user, slug)
            consecutive_errors = 0
        except RuntimeError as exc:
            consecutive_errors += 1
            print(f"[{time.strftime('%H:%M:%S')}] transient status error ({consecutive_errors}): {exc}", flush=True)
            if consecutive_errors >= 5 or time.monotonic() >= deadline:
                return 2
            time.sleep(args.interval)
            continue

        status_str = str(st.get("status") or "").strip()
        lowered = status_str.lower()
        if status_str != last_status:
            print(f"[{time.strftime('%H:%M:%S')}] {user}/{slug} -> status={status_str}", flush=True)
            last_status = status_str

        if lowered not in ("queued", "running", ""):
            print(json.dumps(st, indent=2), flush=True)
            try:
                out = get_output(user, slug)
                lines = parse_kaggle_log(out.get("logNullable") or out.get("log"))
                if args.tail > 0 and len(lines) > args.tail:
                    lines = lines[-args.tail :]
                print("=== KERNEL LOG TAIL ===", flush=True)
                for line in lines:
                    print(line, flush=True)
                files = out.get("files") or []
                print(f"=== OUTPUT FILES ({len(files)}) ===", flush=True)
                for item in files:
                    if isinstance(item, dict):
                        print(f"  - {item.get('fileName') or item.get('name')} ({item.get('totalBytes', '?')} bytes)", flush=True)
            except Exception as exc:
                print(f"[warn] could not fetch output logs: {exc}", flush=True)
            return 0 if lowered == "complete" else 1

        if time.monotonic() >= deadline:
            print(f"[timeout] {user}/{slug} still in status={status_str} after {args.timeout}s", flush=True)
            return 3
        time.sleep(args.interval)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_push = sub.add_parser("push", help="Push a kernel directory containing kernel-metadata.json")
    p_push.add_argument("kernel_dir")
    p_push.add_argument("--no-run", action="store_true")
    p_push.set_defaults(func=cmd_push)

    p_status = sub.add_parser("status", help="Fetch kernel status (<user>/<slug>)")
    p_status.add_argument("ref")
    p_status.set_defaults(func=cmd_status)

    p_logs = sub.add_parser("logs", help="Fetch parsed kernel logs and output files (<user>/<slug>)")
    p_logs.add_argument("ref")
    p_logs.add_argument("--tail", type=int, default=120)
    p_logs.set_defaults(func=cmd_logs)

    p_wait = sub.add_parser("wait", help="Poll kernel status until completion (<user>/<slug>)")
    p_wait.add_argument("ref")
    p_wait.add_argument("--interval", type=int, default=20)
    p_wait.add_argument("--timeout", type=int, default=900)
    p_wait.add_argument("--tail", type=int, default=120)
    p_wait.set_defaults(func=cmd_wait)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
