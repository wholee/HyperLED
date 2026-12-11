"""Decky Loader entry point for the HyperLED plugin.

HyperLED coordinates a local (or remote) HyperHDR ambient-lighting daemon and
the ``hyperled-bridge`` capture process on SteamOS / Linux. Rather than putting
all logic into one monolithic file, the ``Plugin`` class composes six focused
mixins under ``py_modules/hyperled/``:

- ``HyperhdrDatabaseMixin``: SQLite bootstrapping, schema/settings persistence,
  and loopback JSON-RPC token management.
- ``HyperhdrRpcMixin``: Newline-delimited JSON-RPC client for live HyperHDR
  control and background-effect coordination.
- ``ProfilesMixin``: Per-game and default visual profile storage, sanitization,
  diffing, and live/DB application.
- ``ConfigDockMixin``: ``settings.json`` persistence, validation, and udev-based
  dock/undock detection.
- ``ProcessBridgeMixin``: HyperHDR AppImage and ``hyperled-bridge`` subprocess
  lifecycle, log forwarding, CPU tree sampling, and Unix control socket IPC.
- ``UpdaterMixin``: GitHub release checks and in-place plugin self-updates.

Decky Loader instantiates ``Plugin`` once on load, exposes every public
``async def`` method across the MRO as a frontend RPC callable, and drives the
``_main`` / ``_unload`` lifecycle hooks.
"""

import argparse
import asyncio
import json
import logging
import os
import shutil
import signal
import sys
import threading
from pathlib import Path

# Decky runs main.py directly from the plugin root without installing
# py_modules as a package, so prepend it to sys.path before importing hyperled.
_PY_MODULES_DIR = Path(__file__).resolve().parent / "py_modules"
if _PY_MODULES_DIR.is_dir() and str(_PY_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_PY_MODULES_DIR))

from hyperled.decky_shim import install_decky_shim, notify_event_listeners

try:
    import decky
except ImportError:
    decky = install_decky_shim()

from hyperled.capabilities import (
    ensure_bridge_kms_capability,
    has_bridge_kms_capability,
)
from hyperled.config import ConfigDockMixin
from hyperled.constants import (
    ALLOWED_HYPERHDR_BUILDS,
    DEFAULT_CONFIG,
    DEFAULT_JSONSERVER_PORT,
    HYPERHDR_APPIMAGE_FILES,
)
from hyperled.hyperhdr_rpc import HyperhdrRpcMixin
from hyperled.network_db import HyperhdrDatabaseMixin
from hyperled.processes import ProcessBridgeMixin
from hyperled.profiles import ProfilesMixin
from hyperled.updater import UpdaterMixin
from hyperled.web_server import HyperledWebServer


class Plugin(
    HyperhdrDatabaseMixin,
    HyperhdrRpcMixin,
    ProfilesMixin,
    ConfigDockMixin,
    ProcessBridgeMixin,
    UpdaterMixin,
):
    """Decky Loader plugin class composing all HyperLED functional mixins.

    Mixins are cooperatively composed onto a single ``Plugin`` instance so they
    share state attributes initialized in ``__init__`` and call each other via
    ``self``. All public ``async`` methods inherited from these mixins (as well
    as those defined here) are automatically registered as frontend RPC entry
    points by Decky Loader.
    """

    def __init__(self):
        # -----------------------
        # Core process tracking
        # -----------------------
        # Asyncio locks are left as None here and instantiated lazily in
        # _ensure_locks() once Decky's event loop is running, avoiding binding
        # locks to the wrong (or absent) loop at import/construction time.
        self.hyperhdr_proc = None
        self.hyperhdr_log_task = None
        self.hyperhdr_watch_task = None
        self._hyperhdr_stopping = False
        self._hyperhdr_lock = None

        self.pipe_proc = None
        self.pipe_active = False
        self.bridge_log_task = None
        self.bridge_watch_task = None
        self.bridge_connectivity_task = None
        self._bridge_disconnected_since: float | None = None
        self._pipe_stopping = False
        self._pipe_lock = None
        self._game_state_lock = None
        self._update_lock = None
        self._active_bridge_args: list[str] | None = None

        self._shutting_down = False
        self._dock_monitor_proc = None
        self._dock_monitor_task = None
        self._dock_debounce_task = None
        self._update_startup_task = None
        self._update_restart_task = None
        self._cpu_monitor_task = None
        self._web_server: HyperledWebServer | None = None
        # Threading locks guard state accessed from asyncio.to_thread workers
        # (CPU /proc sampling, SQLite DB I/O, tokens.json, and default profile).
        self._cpu_lock = threading.Lock()
        self._cpu_trackers = {
            "hyperhdr": self._new_cpu_tracker(),
            "bridge": self._new_cpu_tracker(),
        }
        self._pending_update_toast: dict | None = None
        self._was_docked = None
        self._resume_hyperhdr_on_dock = False
        self._resume_bridge_on_dock = False
        self._resume_bridge_on_bg_off = False
        self._setconfig_unauth_logged = False
        self._restarting_for_db = False
        self._last_applied_fg: dict | None = None
        self._last_emitted_status: dict | None = None

        self._active_game_app_id = ""
        self._active_applied_profile = ""
        self._profile_apply_lock = None
        # Runtime caches keyed by _current_hyperhdr_state_key() ("local:<pid>"
        # or "remote:<host>:<port>") so profile diffs know what HyperHDR is
        # currently rendering (_live_applied_state) vs what it loaded from its
        # SQLite database at boot (_memory_db_state).
        self._hyperhdr_state_key: str | None = None
        self._live_applied_state: dict | None = None
        self._memory_db_state: dict | None = None

        # -----------------------
        # Directories
        # -----------------------
        self.plugin_dir = Path(decky.DECKY_PLUGIN_DIR)
        self.settings_dir = Path(decky.DECKY_PLUGIN_SETTINGS_DIR)
        self.runtime_dir = Path(decky.DECKY_PLUGIN_RUNTIME_DIR)
        self.user_home = Path(decky.DECKY_USER_HOME)

        self.settings_dir.mkdir(parents=True, exist_ok=True)
        self.games_dir = self.settings_dir / "games"
        self.games_dir.mkdir(parents=True, exist_ok=True)
        self._chown_to_user(self.settings_dir, recursive=True)

        # HyperHDR runtime dir & SQLite database
        self.hyperhdr_dir = self.runtime_dir / "hyperhdr"
        self.hyperhdr_dir.mkdir(parents=True, exist_ok=True)
        self.hyperhdr_db_dir = self.hyperhdr_dir / "db"
        self.hyperhdr_db_file = self.hyperhdr_db_dir / "hyperhdr.db"
        self._db_lock = threading.Lock()

        # Per-host JSON-RPC tokens store
        self.tokens_file = self.settings_dir / "tokens.json"
        self._tokens_lock = threading.Lock()
        self._default_profile_lock = threading.Lock()
        self.host_tokens: dict[str, dict] = {}
        self._load_tokens()

        # -----------------------
        # Config (settings.json)
        # -----------------------
        self.config_file = self.settings_dir / "settings.json"
        self._config_file_mtime_ns: int | None = None
        self.config = dict(DEFAULT_CONFIG)
        self._load_config()
        self._apply_log_level()

        # Ensure bundled binaries are executable; Decky zip extraction or
        # filesystem copies may not preserve +x bits or Linux file capabilities.
        self.bridge = self._resolve_bridge_binary()

        for build_key, filename in HYPERHDR_APPIMAGE_FILES.items():
            candidate = self.plugin_dir / "bin" / filename
            if candidate.exists():
                try:
                    os.chmod(candidate, 0o755)
                except OSError:
                    pass
                decky.logger.debug(f"[HyperLED] AppImage ({build_key}) ready: {candidate}")

        selected_appimage = self._get_hyperhdr_appimage()
        if not selected_appimage.exists():
            decky.logger.error(f"[HyperLED] Selected AppImage not found at {selected_appimage}")

        if not self.bridge.exists():
            decky.logger.error(f"[HyperLED] Bridge not found at {self.bridge}")
        else:
            try:
                os.chmod(self.bridge, 0o755)
            except OSError:
                pass
            self._ensure_bridge_kms_capability()
            decky.logger.debug("[HyperLED] Bridge ready")

    def _resolve_bridge_binary(self) -> Path:
        """Locate ``hyperled-bridge`` in the plugin bundle or standard desktop install paths."""
        candidates = [
            self.plugin_dir / "bin" / "hyperled-bridge",
            self.user_home / ".local" / "bin" / "hyperled-bridge",
            Path("/usr/bin/hyperled-bridge"),
        ]
        which_path = shutil.which("hyperled-bridge")
        if which_path:
            candidates.append(Path(which_path))
        for cand in candidates:
            if cand.is_file():
                return cand
        return candidates[0]

    def _is_root_plugin(self) -> bool:
        """Return True if Decky Loader is running this plugin with root privileges."""
        return os.geteuid() == 0

    def _has_bridge_kms_capability(self) -> bool:
        """Return True if ``hyperled-bridge`` carries a ``security.capability`` xattr."""
        return has_bridge_kms_capability(self.bridge)

    def _is_desktop_capture_supported(self) -> bool:
        """Return True if silent KMS/DRM desktop capture can run without portal prompts."""
        return self._is_root_plugin() or self._has_bridge_kms_capability()

    async def get_desktop_capture_info(self) -> dict:
        """Frontend RPC: report whether silent Desktop Mode KMS capture is available."""
        is_root = self._is_root_plugin()
        has_kms_cap = self._has_bridge_kms_capability()
        return {
            "supported": bool(is_root or has_kms_cap),
            "is_root": bool(is_root),
            "has_kms_cap": bool(has_kms_cap),
        }

    def _ensure_bridge_kms_capability(self) -> None:
        """Grant ``cap_sys_admin+ep`` to ``hyperled-bridge`` when running as root."""
        ensure_bridge_kms_capability(self.bridge)

    def _get_hyperhdr_build(self) -> str:
        """Return the validated HyperHDR AppImage build variant (``custom`` or ``normal``)."""
        raw = str(self.config.get("hyperhdr_build", "custom") or "custom").strip().lower()
        return raw if raw in ALLOWED_HYPERHDR_BUILDS else "custom"

    def _get_hyperhdr_appimage(self, build: str | None = None) -> Path:
        """Resolve the filesystem path to the selected HyperHDR AppImage binary."""
        selected = (build or self._get_hyperhdr_build()).strip().lower()
        filename = HYPERHDR_APPIMAGE_FILES.get(selected, HYPERHDR_APPIMAGE_FILES["custom"])
        candidates = [
            self.plugin_dir / "bin" / filename,
            self.user_home / ".local" / "share" / "hyperled" / "bin" / filename,
            self.user_home / ".local" / "bin" / filename,
            Path("/usr/share/hyperled") / filename,
            Path("/usr/lib/hyperled") / filename,
        ]
        for cand in candidates:
            if cand.is_file():
                return cand
        return candidates[0]

    def _is_debug_logging_enabled(self) -> bool:
        return bool(self.config.get("debug_logging", False))

    def _apply_log_level(self) -> None:
        """Synchronize Decky's logger and all attached handlers with ``debug_logging``."""
        level = logging.DEBUG if self._is_debug_logging_enabled() else logging.INFO
        try:
            decky.logger.setLevel(level)
        except Exception:
            pass
        for handler in getattr(decky.logger, "handlers", ()):
            try:
                handler.setLevel(level)
            except Exception:
                pass

    def _ensure_locks(self):
        """Lazily initialize all ``asyncio.Lock`` objects on the active event loop.

        Must be called at the start of any async entry point that acquires a
        lock, because ``__init__`` may execute before Decky starts its loop.
        """
        if self._hyperhdr_lock is None:
            self._hyperhdr_lock = asyncio.Lock()
        if self._pipe_lock is None:
            self._pipe_lock = asyncio.Lock()
        if self._game_state_lock is None:
            self._game_state_lock = asyncio.Lock()
        if self._profile_apply_lock is None:
            self._profile_apply_lock = asyncio.Lock()
        if self._update_lock is None:
            self._update_lock = asyncio.Lock()

    def _reset_hyperhdr_runtime_state(self) -> None:
        """Invalidate cached live and DB-baseline HyperHDR state snapshots."""
        self._hyperhdr_state_key = None
        self._live_applied_state = None
        self._memory_db_state = None

    async def _emit_status_update(self, *, force: bool = False) -> None:
        """Push the latest HyperHDR, bridge, and background-effect status to the frontend.

        Deduplicates identical consecutive snapshots unless ``force`` is True and
        suppresses emissions while the plugin is shutting down.
        """
        if self._shutting_down:
            return
        try:
            running = await self.status_running()
            bridge = await self.get_bridge_status()
            bg_effect = await self.get_background_effect_status()
            payload = {
                "running": bool(running),
                "bridge": bridge,
                "bg_effect": bg_effect,
            }
            if not force and payload == self._last_emitted_status:
                return
            self._last_emitted_status = payload
            await decky.emit("hyperled_status_changed", payload)
            if not getattr(decky, "DECKY_STANDALONE", False):
                notify_event_listeners("hyperled_status_changed", payload)
        except Exception as e:
            decky.logger.debug(f"[HyperLED] Failed emitting status update: {e}")

    def _current_hyperhdr_state_key(self) -> str | None:
        """Return an identity key for the currently targeted HyperHDR instance.

        For a local daemon this is ``local:<pid>`` (invalidating caches on
        restart); for a remote host it is ``remote:<host>:<json_rpc_port>``.
        Returns ``None`` if no local daemon is alive or no remote host is set.
        """
        raw_host = str(self.config.get("host", "127.0.0.1")).strip()
        if self._is_local_host(raw_host):
            if self._is_proc_alive(self.hyperhdr_proc):
                return f"local:{self.hyperhdr_proc.pid}"
            return None
        clean_host = self._normalize_host_key(self._strip_host_brackets(raw_host))
        if not clean_host:
            return None
        rpc_port = int(self.config.get("json_rpc_port", DEFAULT_JSONSERVER_PORT))
        return f"remote:{clean_host}:{rpc_port}"

    # ---------------------------------------------------
    # Plugin lifecycle
    # ---------------------------------------------------

    async def _main(self):
        """Decky Loader startup hook.

        Bootstraps the HyperHDR SQLite database, re-attaches to any daemon or
        bridge processes that survived a plugin reload, enforces the initial
        docked/undocked policy, autostarts configured services, and launches
        background monitor tasks (dock udev watcher, CPU sampler, updater).
        """
        self._ensure_locks()
        plugin_version = str(getattr(decky, "DECKY_PLUGIN_VERSION", "") or "unknown")
        decky_version = str(getattr(decky, "DECKY_VERSION", "") or "unknown")
        effective_user = str(getattr(decky, "USER", "") or "unknown")
        decky_user = str(getattr(decky, "DECKY_USER", "") or "unknown")
        decky.logger.info(
            f"[HyperLED] Plugin started (version={plugin_version}, decky={decky_version}, "
            f"user={effective_user}, decky_user={decky_user})"
        )
        build = self._get_hyperhdr_build()
        appimage = self._get_hyperhdr_appimage(build)
        decky.logger.info(
            f"[HyperLED] HyperHDR build in use: {build} ({appimage.name})"
        )
        decky.logger.debug(f"[HyperLED] Plugin dir: {self.plugin_dir}")
        decky.logger.debug(f"[HyperLED] Settings dir: {self.settings_dir}")
        decky.logger.debug(f"[HyperLED] Runtime dir: {self.runtime_dir}")
        decky.logger.debug(f"[HyperLED] Active config: {json.dumps(self.config)}")
        db_boot = await asyncio.to_thread(self._bootstrap_hyperhdr_database)
        # Re-attach to daemons that may still be running across a Decky reload.
        self._recover_existing_process()
        if self.pipe_proc is not None:
            st = await self._query_bridge_status()
            if st is not None and st.get("paused"):
                self.pipe_active = False
            elif self.pipe_active:
                await self._finish_task(self.bridge_connectivity_task)
                self.bridge_connectivity_task = asyncio.create_task(
                    self._monitor_bridge_connectivity()
                )
        await self._resolve_stale_socket()

        docked = self._is_docked()
        self._was_docked = docked
        disable_undocked = self.config.get("disable_when_undocked", False)
        decky.logger.debug(
            f"[HyperLED] Initial dock state: {'docked' if docked else 'undocked'} "
            f"(disable_when_undocked={disable_undocked})"
        )

        if disable_undocked and not docked:
            decky.logger.info(
                "[HyperLED] Device is undocked and disable_when_undocked is enabled; skipping autostart"
            )
            await self._stop_services_for_undock(record_resume=False)
        else:
            hyperhdr_was_running = await self.status_running()
            if hyperhdr_was_running and db_boot.get("daemon_reload_needed", False):
                decky.logger.info(
                    "[HyperLED] Restarting running HyperHDR so updated database settings become active"
                )
                try:
                    await self.stop_hyperhdr()
                    await self.start_hyperhdr()
                    hyperhdr_was_running = False
                except Exception as e:
                    decky.logger.error(
                        f"[HyperLED] Failed restarting HyperHDR after database update: {e}"
                    )

            if self.config.get("autostart_hyperhdr", False) and not await self.status_running():
                decky.logger.info("[HyperLED] Autostarting HyperHDR")
                try:
                    await self.start_hyperhdr()
                except Exception as e:
                    decky.logger.error(f"[HyperLED] Autostart HyperHDR failed: {e}")
            elif hyperhdr_was_running:
                # Re-sync profile state onto an already-running recovered daemon
                # without replaying the startup foreground effect.
                await self._apply_initial_profile_after_start(
                    trigger_foreground=False,
                    allow_db_restart=True,
                )

            if self.config.get("autostart_bridge", False) and not await self.status_pipe():
                if self.config.get("autostart_hyperhdr", False) and not hyperhdr_was_running:
                    # Give a freshly launched HyperHDR daemon time to bind its
                    # FlatBuffers socket/port before the bridge attempts to connect.
                    await asyncio.sleep(1.5)
                decky.logger.info("[HyperLED] Autostarting bridge")
                try:
                    await self.start_pipe()
                except Exception as e:
                    decky.logger.error(f"[HyperLED] Autostart bridge failed: {e}")

        self._dock_monitor_task = asyncio.create_task(self._dock_monitor_loop())
        self._cpu_monitor_task = asyncio.create_task(self._cpu_monitor_loop())
        self._handle_startup_update_boot()
        self._update_startup_task = asyncio.create_task(self._startup_update_check_loop())

        if os.environ.get("HYPERLED_NO_WEB", "") != "1":
            web_host = os.environ.get("HYPERLED_WEB_HOST") or str(
                self.config.get("web_ui_host", "127.0.0.1") or "127.0.0.1"
            )
            web_port_env = os.environ.get("HYPERLED_WEB_PORT")
            web_port = (
                int(web_port_env)
                if web_port_env and web_port_env.isdigit()
                else int(self.config.get("web_ui_port", 8095) or 8095)
            )
            self._web_server = HyperledWebServer(self, host=web_host, port=web_port)
            await self._web_server.start()

        await self._emit_status_update(force=True)

    async def _unload(self):
        """Decky Loader teardown hook.

        Sets ``_shutting_down`` to prevent concurrent starts or crash warnings,
        cancels all background monitor tasks, terminates the ``udevadm`` dock
        monitor, and concurrently shuts down the capture bridge and HyperHDR.
        """
        self._ensure_locks()
        if self._shutting_down:
            decky.logger.warning("[HyperLED] _unload called while already shutting down, skipping")
            return
        self._shutting_down = True
        decky.logger.info("[HyperLED] Plugin unloading, stopping bridge and HyperHDR")

        if self._dock_debounce_task is not None:
            self._dock_debounce_task.cancel()
            await self._finish_task(self._dock_debounce_task, timeout=1.0)
            self._dock_debounce_task = None

        if self._dock_monitor_proc is not None:
            await self._terminate_proc(self._dock_monitor_proc, "udevadm", timeout=1.0)
            self._dock_monitor_proc = None

        if self._dock_monitor_task is not None:
            self._dock_monitor_task.cancel()
            await self._finish_task(self._dock_monitor_task, timeout=1.0)
            self._dock_monitor_task = None

        if self._update_startup_task is not None:
            self._update_startup_task.cancel()
            await self._finish_task(self._update_startup_task, timeout=1.0)
            self._update_startup_task = None

        if self._cpu_monitor_task is not None:
            self._cpu_monitor_task.cancel()
            await self._finish_task(self._cpu_monitor_task, timeout=1.0)
            self._cpu_monitor_task = None

        if self._web_server is not None:
            await self._web_server.stop()
            self._web_server = None

        results = await asyncio.gather(
            self.quit_pipe(),
            self.stop_hyperhdr(),
            return_exceptions=True,
        )
        for label, result in zip(("bridge", "HyperHDR"), results):
            if isinstance(result, Exception):
                decky.logger.error(f"[HyperLED] Error stopping {label} during unload: {result}")


def _parse_standalone_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="hyperled",
        description="HyperLED standalone desktop daemon (HyperHDR + capture bridge + local Web UI).",
    )
    parser.add_argument(
        "--config-dir",
        help="Directory for settings.json, tokens.json, and game profiles (default: ~/.config/hyperled)",
    )
    parser.add_argument(
        "--runtime-dir",
        help="Directory for HyperHDR userdata/SQLite DB (default: ~/.local/share/hyperled)",
    )
    parser.add_argument(
        "--plugin-dir",
        help="Base directory containing bin/ and web/ assets (default: directory of main.py)",
    )
    parser.add_argument(
        "--use-decky-config",
        action="store_true",
        help="Use ~/homebrew/settings/HyperLED if present instead of ~/.config/hyperled",
    )
    parser.add_argument(
        "--web-host",
        help="Override Local Web UI bind address (default: settings.json web_ui_host or 127.0.0.1)",
    )
    parser.add_argument(
        "--web-port",
        type=int,
        help="Override Local Web UI HTTP port (default: settings.json web_ui_port or 8095)",
    )
    parser.add_argument(
        "--no-web",
        action="store_true",
        help="Disable the embedded Local Web UI HTTP server",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose debug logging",
    )
    return parser.parse_args(argv)


async def _run_standalone(args: argparse.Namespace) -> None:
    if args.config_dir:
        decky.DECKY_PLUGIN_SETTINGS_DIR = str(Path(args.config_dir).expanduser())
    elif args.use_decky_config:
        decky_cfg = Path(decky.DECKY_USER_HOME) / "homebrew" / "settings" / "HyperLED"
        if decky_cfg.is_dir():
            decky.DECKY_PLUGIN_SETTINGS_DIR = str(decky_cfg)
    if args.runtime_dir:
        decky.DECKY_PLUGIN_RUNTIME_DIR = str(Path(args.runtime_dir).expanduser())
    if args.plugin_dir:
        decky.DECKY_PLUGIN_DIR = str(Path(args.plugin_dir).expanduser())
    if args.web_host:
        os.environ["HYPERLED_WEB_HOST"] = args.web_host
    if args.web_port is not None:
        os.environ["HYPERLED_WEB_PORT"] = str(args.web_port)
    if args.no_web:
        os.environ["HYPERLED_NO_WEB"] = "1"
    if args.debug:
        decky.logger.setLevel(logging.DEBUG)

    plugin = Plugin()
    if args.debug:
        decky.logger.setLevel(logging.DEBUG)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await plugin._main()
    try:
        await stop_event.wait()
    finally:
        await plugin._unload()


if __name__ == "__main__":
    _args = _parse_standalone_args()
    try:
        asyncio.run(_run_standalone(_args))
    except KeyboardInterrupt:
        pass


