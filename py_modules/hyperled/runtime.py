"""Platform-agnostic runtime host abstraction for HyperLED.

Encapsulates logging, frontend event emission, filesystem directories, user
identity, version resolution, and platform mode (``decky``, ``desktop``, or
``batocera``) so the shared controller mixins under ``hyperled/`` never import
``decky`` directly.
"""

from __future__ import annotations

import getpass
import json
import logging
import os
import pwd
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

EmitCallback = Callable[[str, Any], Awaitable[None]]

ALLOWED_PLATFORM_MODES = ("decky", "desktop", "batocera")


def _default_logger() -> logging.Logger:
    logger = logging.getLogger("hyperled")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        logger.addHandler(handler)
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
    return logger


def _resolve_current_user_and_home() -> tuple[str, Path]:
    try:
        pw = pwd.getpwuid(os.getuid())
        return pw.pw_name, Path(pw.pw_dir)
    except Exception:
        user = os.environ.get("USER") or getpass.getuser() or "deck"
        home = Path(os.environ.get("HOME") or Path.home())
        return user, home


def resolve_plugin_version(plugin_dir: Path, fallback: str = "") -> str:
    """Resolve HyperLED version from ``package.json``, explicit fallback, or ``hyperled_core``."""
    pkg_json = plugin_dir / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            ver = str(data.get("version") or "").strip().lstrip("vV")
            if ver:
                return ver
        except Exception:
            pass
    clean_fallback = str(fallback or "").strip().lstrip("vV")
    if clean_fallback:
        return clean_fallback
    try:
        import hyperled_core

        core_ver = str(getattr(hyperled_core, "__version__", "") or "").strip().lstrip("vV")
        if core_ver:
            return core_ver
    except Exception:
        pass
    return "0.0.0"


@dataclass
class RuntimeHost:
    """Host environment injected into the HyperLED controller and its mixins."""

    plugin_dir: Path
    settings_dir: Path
    runtime_dir: Path
    user_home: Path
    user: str = "deck"
    effective_user: str = ""
    plugin_name: str = "HyperLED"
    version: str = "0.0.0"
    platform_mode: str = "desktop"
    platform_version: str = "standalone"
    logger: logging.Logger = field(default_factory=_default_logger)
    emit_fn: EmitCallback | None = None

    def __post_init__(self) -> None:
        self.plugin_dir = Path(self.plugin_dir)
        self.settings_dir = Path(self.settings_dir)
        self.runtime_dir = Path(self.runtime_dir)
        self.user_home = Path(self.user_home)
        if self.platform_mode not in ALLOWED_PLATFORM_MODES:
            raise ValueError(
                f"Unsupported platform_mode {self.platform_mode!r}; "
                f"expected one of {ALLOWED_PLATFORM_MODES}"
            )
        if not self.effective_user:
            self.effective_user = self.user

    @property
    def is_decky(self) -> bool:
        return self.platform_mode == "decky"

    async def emit(self, event: str, payload: Any) -> None:
        """Emit an event to the host frontend (no-op outside Decky)."""
        if self.emit_fn is None:
            return
        await self.emit_fn(event, payload)

    @classmethod
    def from_decky(cls, decky_module: Any) -> "RuntimeHost":
        """Construct a ``RuntimeHost`` from Decky Loader's injected ``decky`` module."""
        plugin_dir = Path(str(getattr(decky_module, "DECKY_PLUGIN_DIR", ".")))
        settings_dir = Path(str(getattr(decky_module, "DECKY_PLUGIN_SETTINGS_DIR", ".")))
        runtime_dir = Path(str(getattr(decky_module, "DECKY_PLUGIN_RUNTIME_DIR", ".")))
        user_home = Path(str(getattr(decky_module, "DECKY_USER_HOME", Path.home())))
        decky_user = str(getattr(decky_module, "DECKY_USER", "") or "deck")
        effective_user = str(getattr(decky_module, "USER", "") or decky_user)
        plugin_name = str(getattr(decky_module, "DECKY_PLUGIN_NAME", "") or "HyperLED")
        decky_version = str(getattr(decky_module, "DECKY_VERSION", "") or "unknown")
        raw_version = str(getattr(decky_module, "DECKY_PLUGIN_VERSION", "") or "")
        version = resolve_plugin_version(plugin_dir, fallback=raw_version)
        logger = getattr(decky_module, "logger", None) or _default_logger()
        emit_fn = getattr(decky_module, "emit", None)
        mode = "desktop" if decky_version == "standalone" else "decky"

        return cls(
            plugin_dir=plugin_dir,
            settings_dir=settings_dir,
            runtime_dir=runtime_dir,
            user_home=user_home,
            user=decky_user,
            effective_user=effective_user,
            plugin_name=plugin_name,
            version=version,
            platform_mode=mode,
            platform_version=decky_version,
            logger=logger,
            emit_fn=emit_fn if callable(emit_fn) else None,
        )

    @classmethod
    def from_standalone(
        cls,
        *,
        plugin_dir: Path | str | None = None,
        settings_dir: Path | str | None = None,
        runtime_dir: Path | str | None = None,
        user_home: Path | str | None = None,
        platform_mode: str = "desktop",
        logger: logging.Logger | None = None,
    ) -> "RuntimeHost":
        """Construct a ``RuntimeHost`` for standalone Linux Desktop or Batocera execution."""
        cur_user, default_home = _resolve_current_user_and_home()
        resolved_home = Path(
            user_home
            or os.environ.get("DECKY_USER_HOME")
            or default_home
        )

        if plugin_dir is not None:
            resolved_plugin_dir = Path(plugin_dir)
        elif os.environ.get("DECKY_PLUGIN_DIR"):
            resolved_plugin_dir = Path(os.environ["DECKY_PLUGIN_DIR"])
        else:
            # Default: repo/install root containing py_modules/ and bin/
            resolved_plugin_dir = Path(__file__).resolve().parents[2]

        homebrew_settings = resolved_home / "homebrew" / "settings" / "HyperLED"
        homebrew_data = resolved_home / "homebrew" / "data" / "HyperLED"
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME") or (resolved_home / ".config"))
        xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (resolved_home / ".local" / "share"))

        if settings_dir is not None:
            resolved_settings_dir = Path(settings_dir)
        elif os.environ.get("DECKY_PLUGIN_SETTINGS_DIR"):
            resolved_settings_dir = Path(os.environ["DECKY_PLUGIN_SETTINGS_DIR"])
        elif (homebrew_settings / "settings.json").is_file():
            resolved_settings_dir = homebrew_settings
        else:
            resolved_settings_dir = xdg_config / "hyperled"

        if runtime_dir is not None:
            resolved_runtime_dir = Path(runtime_dir)
        elif os.environ.get("DECKY_PLUGIN_RUNTIME_DIR"):
            resolved_runtime_dir = Path(os.environ["DECKY_PLUGIN_RUNTIME_DIR"])
        elif homebrew_data.is_dir():
            resolved_runtime_dir = homebrew_data
        else:
            resolved_runtime_dir = xdg_data / "hyperled"

        version = resolve_plugin_version(resolved_plugin_dir)
        return cls(
            plugin_dir=resolved_plugin_dir,
            settings_dir=resolved_settings_dir,
            runtime_dir=resolved_runtime_dir,
            user_home=resolved_home,
            user=str(os.environ.get("DECKY_USER") or cur_user),
            effective_user=cur_user,
            plugin_name="HyperLED",
            version=version,
            platform_mode=platform_mode,
            platform_version="standalone",
            logger=logger or _default_logger(),
            emit_fn=None,
        )
