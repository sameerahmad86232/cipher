#!/usr/bin/env python3
"""Read-only Modal volume auditor & safe `data/uqab_11/` uploader.

GUARDRAILS ENFORCED:
- NEVER touches `uqab-10-qwen35-9b` or `ap-fKRSPfhbVXcuK160v1DHPM`.
- NEVER writes inside `data/uqab_10/` or `outputs/uqab_10/`.
- Only READS `uqab-llm-vol/data/{kaeshur_quran,kaeshir_dictionary,koshur_kalaam,uqab_02}`.
- Only WRITES under `uqab-llm-vol/data/uqab_11/`.

Run locally or anywhere `modal` is installed and authenticated:
    python3 scripts/kashmiri_qa/modal_audit_and_sync.py audit
    python3 scripts/kashmiri_qa/modal_audit_and_sync.py sync --local-dir data/uqab_11
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

VOLUME_NAME = "uqab-llm-vol"
READONLY_SUBDIRS = ("kaeshur_quran", "kaeshir_dictionary", "koshur_kalaam", "uqab_02")
ALLOWED_UPLOAD_PREFIX = "data/uqab_11"


def _ensure_safe_target(remote_path: str) -> None:
    clean = remote_path.strip("/")
    if "uqab_10" in clean or not clean.startswith(ALLOWED_UPLOAD_PREFIX):
        raise ValueError(f"GUARDRAIL VIOLATION: refusing to write to {remote_path!r}. Only {ALLOWED_UPLOAD_PREFIX}/ is permitted.")


def cmd_audit() -> None:
    for sub in READONLY_SUBDIRS:
        remote = f"data/{sub}"
        print(f"=== modal volume ls {VOLUME_NAME} {remote} ===")
        subprocess.run(["modal", "volume", "ls", VOLUME_NAME, remote], check=False)


def cmd_sync(local_dir: Path, remote_prefix: str = ALLOWED_UPLOAD_PREFIX, dry_run: bool = False) -> None:
    _ensure_safe_target(remote_prefix)
    if not local_dir.is_dir():
        raise FileNotFoundError(f"Local directory not found: {local_dir}")
    for f in sorted(local_dir.iterdir()):
        if not f.is_file():
            continue
        dest = f"{remote_prefix.strip('/')}/{f.name}"
        _ensure_safe_target(dest)
        cmd = ["modal", "volume", "put", VOLUME_NAME, str(f), dest]
        if dry_run:
            print("[dry-run]", " ".join(cmd))
        else:
            print("+", " ".join(cmd))
            subprocess.run(cmd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("audit", help="Read-only listing of uqab-llm-vol/data/*")
    sp_sync = sub.add_parser("sync", help="Safely upload data/uqab_11/* to uqab-llm-vol/data/uqab_11/")
    sp_sync.add_argument("--local-dir", type=Path, default=Path("data/uqab_11"))
    sp_sync.add_argument("--remote-prefix", default=ALLOWED_UPLOAD_PREFIX)
    sp_sync.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.command == "audit":
        cmd_audit()
    else:
        cmd_sync(args.local_dir, args.remote_prefix, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
