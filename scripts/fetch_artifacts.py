#!/usr/bin/env python3
"""Download and SHA-256-verify pinned HyperLED binary artifacts from GitHub Releases.

Reads ``artifacts.lock.json`` and populates an output directory (default: ``bin/``)
with the runtime binaries and license files expected by HyperLED:

- ``HyperHDR-custom.AppImage`` (from ``wholee/HyperLED-hyperhdr``)
- ``LICENSE-HyperHDR``
- ``3RD_PARTY_LICENSES-HyperHDR``
- ``hyperled-bridge`` (from ``wholee/HyperLED-bridge``)
- ``hyperled-tray`` (from ``wholee/HyperLED-bridge``, when present in lockfile)

Usage:
    ./scripts/fetch_artifacts.py [--lock PATH] [--out DIR] [--arch x86_64|aarch64]
                                 [--bridge-variant full|kms] [--appimage-name NAME]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path


def _detect_arch() -> str:
    machine = platform.machine().strip().lower()
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    if machine in ("aarch64", "arm64"):
        return "aarch64"
    raise SystemExit(f"Unsupported host architecture: {machine}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _download_verified(url: str, expected_sha256: str, dest: Path, mode: int) -> None:
    expected = expected_sha256.strip().lower()
    if not expected or len(expected) != 64:
        raise SystemExit(f"Invalid SHA-256 digest in lockfile for {dest.name}: {expected_sha256!r}")

    if dest.is_file() and _sha256_file(dest) == expected:
        os.chmod(dest, mode)
        print(f"[fetch_artifacts] Up-to-date {dest.name} ({expected[:12]}...)", flush=True)
        return

    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        print(f"[fetch_artifacts] Downloading {url} -> {dest}", flush=True)
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "HyperLED-fetch-artifacts/2.2"},
        )
        with urllib.request.urlopen(req, timeout=300) as resp, tmp_path.open("wb") as out_fh:
            shutil.copyfileobj(resp, out_fh)

        actual = _sha256_file(tmp_path)
        if actual != expected:
            raise SystemExit(
                f"SHA-256 mismatch for {dest.name} from {url}:\n"
                f"  expected: {expected}\n"
                f"  actual:   {actual}"
            )
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, dest)
        print(f"[fetch_artifacts] Verified {dest.name} ({actual[:12]}...)", flush=True)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def build_download_plan(
    lock_data: dict,
    out_dir: Path,
    arch: str,
    bridge_variant: str = "full",
    appimage_name: str = "HyperHDR-custom.AppImage",
) -> list[tuple[str, str, Path, int]]:
    hyperhdr = lock_data["hyperhdr"]
    h_repo = hyperhdr["repo"]
    h_ver = hyperhdr["version"]
    h_arch = hyperhdr["artifacts"].get(arch)
    if not isinstance(h_arch, dict) or "appimage" not in h_arch:
        raise SystemExit(f"No HyperHDR appimage entry for architecture '{arch}'")
    h_common = hyperhdr["artifacts"]["common"]

    downloads: list[tuple[str, str, Path, int]] = [
        (
            f"https://github.com/{h_repo}/releases/download/{h_ver}/{h_arch['appimage']['filename']}",
            h_arch["appimage"]["sha256"],
            out_dir / appimage_name,
            0o755,
        ),
        (
            f"https://github.com/{h_repo}/releases/download/{h_ver}/{h_common['license']['filename']}",
            h_common["license"]["sha256"],
            out_dir / "LICENSE-HyperHDR",
            0o644,
        ),
        (
            f"https://github.com/{h_repo}/releases/download/{h_ver}/{h_common['third_party_licenses']['filename']}",
            h_common["third_party_licenses"]["sha256"],
            out_dir / "3RD_PARTY_LICENSES-HyperHDR",
            0o644,
        ),
    ]

    bridge = lock_data["bridge"]
    b_repo = bridge["repo"]
    b_ver = bridge["version"]
    b_entry = bridge["artifacts"].get(arch, {}).get(bridge_variant)
    if not isinstance(b_entry, dict):
        raise SystemExit(
            f"No hyperled-bridge '{bridge_variant}' entry for architecture '{arch}'"
        )
    downloads.append(
        (
            f"https://github.com/{b_repo}/releases/download/{b_ver}/{b_entry['filename']}",
            b_entry["sha256"],
            out_dir / "hyperled-bridge",
            0o755,
        )
    )
    b_tray = bridge["artifacts"].get(arch, {}).get("tray")
    if isinstance(b_tray, dict):
        downloads.append(
            (
                f"https://github.com/{b_repo}/releases/download/{b_ver}/{b_tray['filename']}",
                b_tray["sha256"],
                out_dir / "hyperled-tray",
                0o755,
            )
        )

    return downloads


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lock",
        type=Path,
        default=repo_root / "artifacts.lock.json",
        help="Path to artifacts.lock.json",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=repo_root / "bin",
        help="Destination directory for verified binaries",
    )
    parser.add_argument(
        "--arch",
        choices=("x86_64", "aarch64"),
        default=None,
        help="Target CPU architecture (defaults to host uname -m)",
    )
    parser.add_argument(
        "--bridge-variant",
        choices=("full", "kms"),
        default="full",
        help="Bridge binary variant to fetch (full or kms)",
    )
    parser.add_argument(
        "--appimage-name",
        default="HyperHDR-custom.AppImage",
        help="Output filename for the HyperHDR AppImage",
    )
    args = parser.parse_args(argv)

    arch = args.arch or _detect_arch()
    lock_data = json.loads(args.lock.read_text(encoding="utf-8"))
    downloads = build_download_plan(
        lock_data,
        out_dir=args.out,
        arch=arch,
        bridge_variant=args.bridge_variant,
        appimage_name=args.appimage_name,
    )

    for url, sha256, dest, mode in downloads:
        _download_verified(url, sha256, dest, mode)

    return 0


if __name__ == "__main__":
    sys.exit(main())
