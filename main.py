"""Decky Loader entry point for the HyperLED plugin.

Wraps the platform-agnostic :class:`hyperled.controller.HyperledController`
with Decky's :class:`hyperled.updater.UpdaterMixin` and injects a
:class:`hyperled.runtime.RuntimeHost` backed by Decky Loader's runtime module.

Also supports standalone invocation via ``python3 main.py --standalone`` or
``python3 main.py --standalone-desktop`` (with optional ``--config-dir``,
``--runtime-dir``, and ``--plugin-dir`` overrides).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Decky runs main.py directly from the plugin root without installing
# py_modules as a package, so prepend it to sys.path before importing hyperled.
_PLUGIN_ROOT = Path(__file__).resolve().parent
_PY_MODULES_DIR = _PLUGIN_ROOT / "py_modules"
if _PY_MODULES_DIR.is_dir() and str(_PY_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_PY_MODULES_DIR))

try:
    import decky
except ImportError:
    decky = None  # type: ignore[assignment]

from hyperled.controller import HyperledController, main_cli
from hyperled.runtime import RuntimeHost
from hyperled.updater import UpdaterMixin


class Plugin(HyperledController, UpdaterMixin):
    """Decky Loader plugin class composing ``HyperledController`` and ``UpdaterMixin``."""

    def __init__(self, host: RuntimeHost | None = None):
        if host is None:
            if decky is not None:
                host = RuntimeHost.from_decky(decky)
            else:
                host = RuntimeHost.from_standalone(plugin_dir=_PLUGIN_ROOT)
        super().__init__(host=host)

    async def _start_platform_hooks(self) -> None:
        if self.host.is_decky:
            self._handle_startup_update_boot()
            self._update_startup_task = asyncio.create_task(
                self._startup_update_check_loop()
            )


if __name__ == "__main__":
    if any(
        flag in sys.argv[1:]
        for flag in ("--standalone-desktop", "--standalone", "--config-dir", "--runtime-dir", "--plugin-dir")
    ):
        sys.exit(main_cli(sys.argv[1:], controller_cls=Plugin, default_plugin_dir=_PLUGIN_ROOT))
