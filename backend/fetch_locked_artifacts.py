#!/usr/bin/env python3
"""Fetch and SHA-256-verify locked prebuilt binaries inside backend/Dockerfile."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path


def main() -> int:
    arch = sys.argv[1] if len(sys.argv) > 1 else "x86_64"
    custom_appimage_name = (
        sys.argv[2] if len(sys.argv) > 2 else "HyperHDR-custom.AppImage"
    )
    lock = json.loads(
        Path("/workspace/artifacts.lock.json").read_text(encoding="utf-8")
    )
    out_dir = Path("/workspace/out")
    out_dir.mkdir(parents=True, exist_ok=True)

    h = lock["hyperhdr"]
    h_base = f"https://github.com/{h['repo']}/releases/download/{h['version']}"
    h_arch = h["artifacts"][arch]["appimage"]
    h_common = h["artifacts"]["common"]

    b = lock["bridge"]
    b_base = f"https://github.com/{b['repo']}/releases/download/{b['version']}"
    b_arch = b["artifacts"][arch]["full"]
    b_tray = b["artifacts"][arch]["tray"]

    items = [
        (
            f"{h_base}/{h_arch['filename']}",
            h_arch["sha256"],
            out_dir / custom_appimage_name,
            0o755,
        ),
        (
            f"{h_base}/{h_common['license']['filename']}",
            h_common["license"]["sha256"],
            out_dir / "LICENSE-HyperHDR",
            0o644,
        ),
        (
            f"{h_base}/{h_common['third_party_licenses']['filename']}",
            h_common["third_party_licenses"]["sha256"],
            out_dir / "3RD_PARTY_LICENSES-HyperHDR",
            0o644,
        ),
        (
            f"{b_base}/{b_arch['filename']}",
            b_arch["sha256"],
            out_dir / "hyperled-bridge",
            0o755,
        ),
        (
            f"{b_base}/{b_tray['filename']}",
            b_tray["sha256"],
            out_dir / "hyperled-tray",
            0o755,
        ),
    ]

    for url, expected, dest, mode in items:
        print(f"Fetching {url} -> {dest}", flush=True)
        req = urllib.request.Request(
            url, headers={"User-Agent": "HyperLED-backend-build/2.0"}
        )
        with urllib.request.urlopen(req, timeout=300) as resp, dest.open("wb") as fh:
            shutil.copyfileobj(resp, fh)
        actual = hashlib.sha256(dest.read_bytes()).hexdigest()
        if actual != expected.lower():
            raise SystemExit(
                f"SHA-256 mismatch for {dest.name}: expected {expected}, got {actual}"
            )
        os.chmod(dest, mode)
        print(f"Verified {dest.name}: {actual}", flush=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
