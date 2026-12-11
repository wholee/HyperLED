"""Standalone ``decky`` compatibility shim for running HyperLED outside Decky Loader.

When ``main.py`` is executed directly on a desktop Linux install (CachyOS,
Bazzite Desktop, or any standard Linux distro without Decky Loader), calling
:func:`install_decky_shim` registers a lightweight ``decky`` module in
``sys.modules`` backed by stdlib ``logging``, XDG paths, and an in-process
async event broadcaster so none of the six ``hyperled`` mixins need changes to
their ``import decky`` statements.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import pwd
import sys
import types
from pathlib import Path
from typing import Any, Callable


_EVENT_LISTENERS: set[Callable[[str, Any], None]] = set()


def register_event_listener(callback: Callable[[str, Any], None]) -> None:
    """Register a synchronous callback ``(event_name, payload)`` for emitted events."""
    _EVENT_LISTENERS.add(callback)


def unregister_event_listener(callback: Callable[[str, Any], None]) -> None:
    """Remove a previously registered event listener."""
    _EVENT_LISTENERS.discard(callback)


def notify_event_listeners(event: str, payload: Any = None) -> None:
    """Deliver an event to all registered local listeners (e.g. Web UI SSE streams)."""
    for cb in list(_EVENT_LISTENERS):
        try:
            cb(event, payload)
        except Exception:
            pass


def _resolve_username() -> str:
    env_user = os.environ.get("USER") or os.environ.get("LOGNAME")
    if env_user:
        return env_user
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return "user"


def _resolve_plugin_version(plugin_dir: Path) -> str:
    for candidate in (plugin_dir / "package.json", plugin_dir / "plugin.json"):
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                ver = str(data.get("version") or "").strip()
                if ver:
                    return ver
            except Exception:
                pass
    return "standalone"


def _default_settings_dir(user_home: Path) -> Path:
    env_cfg = os.environ.get("HYPERLED_CONFIG_DIR")
    if env_cfg:
        return Path(env_cfg).expanduser()
    xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (user_home / ".config"))
    return xdg_cfg / "hyperled"


def _default_runtime_dir(user_home: Path) -> Path:
    env_rt = os.environ.get("HYPERLED_RUNTIME_DIR")
    if env_rt:
        return Path(env_rt).expanduser()
    xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (user_home / ".local/share"))
    return xdg_data / "hyperled"


def install_decky_shim(
    *,
    plugin_dir: Path | str | None = None,
    settings_dir: Path | str | None = None,
    runtime_dir: Path | str | None = None,
    user_home: Path | str | None = None,
    debug: bool = False,
) -> types.ModuleType:
    """Create and register a standalone ``decky`` module in ``sys.modules``.

    If a real ``decky`` module is already loaded, it is returned unchanged.
    """
    existing = sys.modules.get("decky")
    if existing is not None and not getattr(existing, "DECKY_STANDALONE", False):
        return existing

    resolved_home = Path(
        user_home or os.environ.get("HYPERLED_USER_HOME") or Path.home()
    ).expanduser()
    resolved_plugin = Path(
        plugin_dir
        or os.environ.get("HYPERLED_PLUGIN_DIR")
        or Path(__file__).resolve().parents[2]
    ).expanduser()
    resolved_settings = (
        Path(settings_dir).expanduser()
        if settings_dir
        else _default_settings_dir(resolved_home)
    )
    resolved_runtime = (
        Path(runtime_dir).expanduser()
        if runtime_dir
        else _default_runtime_dir(resolved_home)
    )
    username = _resolve_username()

    logger = logging.getLogger("hyperled")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s [%(levelname)s] %(message)s",
                datefmt="%H:%M:%S",
            )
        )
        logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False

    mod = types.ModuleType("decky")
    mod.DECKY_STANDALONE = True
    mod.DECKY_PLUGIN_DIR = str(resolved_plugin)
    mod.DECKY_PLUGIN_SETTINGS_DIR = str(resolved_settings)
    mod.DECKY_PLUGIN_RUNTIME_DIR = str(resolved_runtime)
    mod.DECKY_USER_HOME = str(resolved_home)
    mod.DECKY_USER = username
    mod.USER = username
    mod.DECKY_PLUGIN_NAME = "HyperLED"
    mod.DECKY_PLUGIN_VERSION = _resolve_plugin_version(resolved_plugin)
    mod.DECKY_VERSION = "standalone"
    mod.logger = logger

    async def emit(event: str, payload: Any = None) -> None:
        notify_event_listeners(event, payload)
        await asyncio.sleep(0)

    mod.emit = emit
    sys.modules["decky"] = mod
    return mod
