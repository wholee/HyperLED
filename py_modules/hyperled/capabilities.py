"""Linux file capability helpers for silent Desktop Mode KMS/DRM capture.

This module isolates the only privileged operation performed by the
``HyperLED-root.zip`` build: applying ``cap_sys_admin+ep`` to the
``hyperled-bridge`` binary so it can read KMS/DRM display framebuffers in
Desktop Mode without triggering interactive screen-sharing prompts.

Both HyperHDR and ``hyperled-bridge`` themselves drop privileges and run as
the unprivileged ``deck`` user.
"""

import logging
import os
import shutil
import subprocess
from pathlib import Path


def has_bridge_kms_capability(bridge_path: Path) -> bool:
    """Return True if ``hyperled-bridge`` carries a ``security.capability`` xattr."""
    if not bridge_path.exists():
        return False
    try:
        cap = os.getxattr(bridge_path, "security.capability")
        return bool(cap)
    except OSError:
        return False


def ensure_bridge_kms_capability(
    bridge_path: Path,
    logger: logging.Logger | None = None,
) -> None:
    """Grant ``cap_sys_admin+ep`` to ``hyperled-bridge`` when running as root.

    The bridge is launched with privileges dropped to the Steam Deck user so
    it can access the user's Wayland/Gamescope socket. Setting
    ``cap_sys_admin+ep`` allows the unprivileged bridge to read KMS/DRM
    framebuffers silently in Desktop Mode without triggering an interactive
    xdg-desktop-portal screencast prompt.
    """
    log = logger or logging.getLogger("hyperled")
    if os.geteuid() != 0 or not bridge_path.exists():
        return
    setcap_bin = (
        shutil.which("setcap")
        or ("/usr/bin/setcap" if os.path.exists("/usr/bin/setcap") else None)
        or ("/usr/sbin/setcap" if os.path.exists("/usr/sbin/setcap") else None)
    )
    if not setcap_bin:
        log.debug("[HyperLED] setcap not found; silent KMS desktop capture unavailable")
        return
    try:
        res = subprocess.run(
            [setcap_bin, "cap_sys_admin+ep", str(bridge_path)],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if res.returncode == 0:
            log.debug(
                "[HyperLED] Applied cap_sys_admin+ep to bridge for silent KMS desktop capture"
            )
        else:
            err_txt = (res.stderr or res.stdout or "").strip()
            log.debug(
                f"[HyperLED] setcap cap_sys_admin+ep skipped (rc={res.returncode}): {err_txt}"
            )
    except Exception as e:
        log.debug(f"[HyperLED] Failed applying cap_sys_admin+ep to bridge: {e}")
