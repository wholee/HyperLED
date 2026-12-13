"""Minimal pure-stdlib ``decky`` runtime shim for standalone Desktop Mode fallback.

When Decky Loader (``plugin_loader.service``) is running, Decky injects its own
``decky`` Python module. When Decky Loader is stopped, uninstalled, or broken in
SteamOS Desktop Mode, ``python3 main.py --standalone-desktop`` imports this shim
so the exact same ``Plugin`` backend, Local Web UI (``127.0.0.1:8095``), and
``hyperled-tray`` icon run seamlessly against the user's existing
``~/homebrew/settings/HyperLED`` and ``~/homebrew/data/HyperLED`` directories.
"""

from __future__ import annotations

import json
import logging
import os
import pwd
from pathlib import Path
from typing import Any, Callable, Coroutine


def _resolve_home_and_user() -> tuple[Path, str]:
    uid = os.getuid()
    try:
        pw = pwd.getpwuid(uid)
        return Path(pw.pw_dir), pw.pw_name
    except KeyError:
        home = Path(os.environ.get("HOME") or "/home/deck")
        return home, os.environ.get("USER") or "deck"


_PLUGIN_DIR = Path(__file__).resolve().parent.parent.parent
_USER_HOME, _USERNAME = _resolve_home_and_user()

# Match Decky Loader's directory layout when installed under ~/homebrew/plugins/<Name>,
# falling back to XDG config/data directories for custom standalone paths.
if _PLUGIN_DIR.parent.name == "plugins" and (_PLUGIN_DIR.parent.parent / "settings").exists():
    _HOMEBREW_ROOT = _PLUGIN_DIR.parent.parent
    _SETTINGS_DIR = _HOMEBREW_ROOT / "settings" / _PLUGIN_DIR.name
    _RUNTIME_DIR = _HOMEBREW_ROOT / "data" / _PLUGIN_DIR.name
elif (_USER_HOME / "homebrew").is_dir():
    _HOMEBREW_ROOT = _USER_HOME / "homebrew"
    _SETTINGS_DIR = _HOMEBREW_ROOT / "settings" / "HyperLED"
    _RUNTIME_DIR = _HOMEBREW_ROOT / "data" / "HyperLED"
else:
    _SETTINGS_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or (_USER_HOME / ".config")) / "hyperled"
    _RUNTIME_DIR = Path(os.environ.get("XDG_DATA_HOME") or (_USER_HOME / ".local/share")) / "hyperled"


def _read_plugin_version() -> str:
    pkg_json = _PLUGIN_DIR / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version"):
                return str(data["version"])
        except Exception:
            pass
    return "2.2.2"


DECKY_PLUGIN_DIR = str(os.environ.get("DECKY_PLUGIN_DIR") or _PLUGIN_DIR)
DECKY_PLUGIN_SETTINGS_DIR = str(os.environ.get("DECKY_PLUGIN_SETTINGS_DIR") or _SETTINGS_DIR)
DECKY_PLUGIN_RUNTIME_DIR = str(os.environ.get("DECKY_PLUGIN_RUNTIME_DIR") or _RUNTIME_DIR)
DECKY_USER_HOME = str(os.environ.get("DECKY_USER_HOME") or _USER_HOME)
DECKY_PLUGIN_VERSION = _read_plugin_version()
DECKY_VERSION = "standalone"
USER = _USERNAME
DECKY_USER = _USERNAME

logger = logging.getLogger("hyperled-standalone")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)

_event_listeners: list[Callable[[str, Any], Coroutine[Any, Any, None]]] = []


def add_event_listener(cb: Callable[[str, Any], Coroutine[Any, Any, None]]) -> None:
    if cb not in _event_listeners:
        _event_listeners.append(cb)


async def emit(event: str, payload: Any = None) -> None:
    for cb in list(_event_listeners):
        try:
            await cb(event, payload)
        except Exception:
            pass
