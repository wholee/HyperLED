"""Decky Loader entry point for the HyperLED plugin.

HyperLED coordinates a local (or remote) HyperHDR ambient-lighting daemon and
the ``hyperled-bridge`` capture process on SteamOS / Linux. Rather than putting
all logic into one monolithic file, the ``Plugin`` class composes six focused
mixins under ``py_modules/hyperled/``:

- ``HyperhdrDatabaseMixin``: Pre-start SQLite bootstrapping and profile staging
  for local headless HyperHDR instances.
- ``HyperhdrRpcMixin``: Ephemeral-secret-authenticated loopback JSON-RPC client
  for live HyperHDR control and background-effect coordination.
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

import asyncio
import json
import logging
import os
import sys
import threading
from pathlib import Path

# Decky runs main.py directly from the plugin root without installing
# py_modules as a package, so prepend it to sys.path before importing hyperled.
_PY_MODULES_DIR = Path(__file__).resolve().parent / "py_modules"
if _PY_MODULES_DIR.is_dir() and str(_PY_MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(_PY_MODULES_DIR))

try:
    import decky
except ImportError:
    from hyperled import decky_shim as decky  # type: ignore
    sys.modules["decky"] = decky

from hyperled.capabilities import (
    ensure_bridge_kms_capability,
    has_bridge_kms_capability,
)
from hyperled.config import ConfigDockMixin
from hyperled.constants import (
    DEFAULT_CONFIG,
    DEFAULT_JSONSERVER_PORT,
    HYPERHDR_APPIMAGE_FILENAME,
)
from hyperled.hyperhdr_rpc import HyperhdrRpcMixin
from hyperled.led_setup import LedSetupMixin
from hyperled.network_db import HyperhdrDatabaseMixin
from hyperled.processes import ProcessBridgeMixin
from hyperled.profile_watcher import ProfileWatcherMixin
from hyperled.profiles import ProfilesMixin
from hyperled.updater import UpdaterMixin
from hyperled.web_tray import WebTrayMixin


class Plugin(
    HyperhdrDatabaseMixin,
    HyperhdrRpcMixin,
    LedSetupMixin,
    ProfilesMixin,
    ProfileWatcherMixin,
    ConfigDockMixin,
    ProcessBridgeMixin,
    UpdaterMixin,
    WebTrayMixin,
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
        self._bridge_hdr_detected = False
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
        self._led_test_task = None
        # Threading locks guard state accessed from asyncio.to_thread workers
        # (CPU /proc sampling, SQLite DB I/O, and default profile).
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
        self._rpc_secret: str = ""
        self._flatbuf_socket_path: str = ""
        self._last_applied_fg: dict | None = None
        self._last_emitted_status: dict | None = None
        self._hardware_info: dict | None = None
        self._force_debug = False

        self._active_game_app_id = ""
        self._active_applied_profile = ""
        self._manual_pinned_profile = ""
        self._auto_matched_profile = ""
        self._auto_match_reason = ""
        self._decky_game_active = False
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
        self._default_profile_lock = threading.Lock()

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
        self.bridge = self.plugin_dir / "bin/hyperled-bridge"
        self.tray = self.plugin_dir / "bin/hyperled-tray"
        self._init_web_tray_state()
        self._init_profile_watcher_state()
        self._init_video_tap_state()

        appimage = self._get_hyperhdr_appimage()
        if appimage.exists():
            try:
                os.chmod(appimage, 0o755)
            except OSError:
                pass
            decky.logger.debug(f"[HyperLED] AppImage ready: {appimage}")
        else:
            decky.logger.error(f"[HyperLED] Bundled AppImage not found at {appimage}")

        if not self.bridge.exists():
            decky.logger.error(f"[HyperLED] Bridge not found at {self.bridge}")
        else:
            os.chmod(self.bridge, 0o755)
            self._ensure_bridge_kms_capability()
            decky.logger.debug("[HyperLED] Bridge ready")

        if self.tray.exists():
            try:
                os.chmod(self.tray, 0o755)
            except OSError:
                pass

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
        """Frontend RPC: report silent KMS desktop capture capability and internal panel presence."""
        is_root = self._is_root_plugin()
        has_kms_cap = self._has_bridge_kms_capability()
        hw_info = await asyncio.to_thread(self._refresh_hardware_info)
        return {
            "supported": bool(is_root or has_kms_cap),
            "is_root": bool(is_root),
            "has_kms_cap": bool(has_kms_cap),
            "has_internal_panel": bool(hw_info.get("has_internal_panel", True)),
            "form_factor": str(hw_info.get("form_factor", "handheld")),
        }

    def _ensure_bridge_kms_capability(self) -> None:
        """Grant ``cap_sys_admin+ep`` to ``hyperled-bridge`` when running as root."""
        ensure_bridge_kms_capability(self.bridge)

    def _get_hyperhdr_appimage(self) -> Path:
        """Resolve the filesystem path to the bundled HyperHDR AppDir or AppImage binary.

        Prefers a pre-extracted AppDir ``AppRun`` (avoiding FUSE mounts and
        ``/tmp`` extraction overhead when packaged pre-extracted) and falls back
        to the bundled ``.AppImage``.
        """
        filename = HYPERHDR_APPIMAGE_FILENAME
        stem = filename[:-9] if filename.endswith(".AppImage") else filename
        appdir_apprun = self.plugin_dir / "bin" / stem / "AppRun"
        if appdir_apprun.is_file():
            return appdir_apprun
        return self.plugin_dir / "bin" / filename

    def _is_debug_logging_enabled(self) -> bool:
        return bool(self._force_debug or self.config.get("debug_logging", False))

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
        self._ensure_web_tray_locks()
        self._ensure_video_tap_locks()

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
            profile_state = await self.get_profile_state()
            payload = {
                "running": bool(running),
                "bridge": bridge,
                "bg_effect": bg_effect,
                "profile": profile_state,
            }
            if not force and payload == self._last_emitted_status:
                return
            self._last_emitted_status = payload
            self._broadcast_web_sse_status(payload)
            await decky.emit("hyperled_status_changed", payload)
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
        appimage = self._get_hyperhdr_appimage()
        decky.logger.info(
            f"[HyperLED] HyperHDR binary in use: {appimage.name}"
        )
        decky.logger.debug(f"[HyperLED] Plugin dir: {self.plugin_dir}")
        decky.logger.debug(f"[HyperLED] Settings dir: {self.settings_dir}")
        decky.logger.debug(f"[HyperLED] Runtime dir: {self.runtime_dir}")
        decky.logger.debug(f"[HyperLED] Active config: {json.dumps(self.config)}")
        # Re-attach to daemons that may still be running across a Decky reload.
        self._recover_existing_process()
        if not await self.status_running():
            await asyncio.to_thread(self._bootstrap_hyperhdr_database)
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

        hw_info = await asyncio.to_thread(self._refresh_hardware_info)
        dmi_vendor = hw_info.get("sys_vendor") or hw_info.get("board_vendor") or "?"
        dmi_model = hw_info.get("product_name") or hw_info.get("board_name") or "?"
        os_label = f"{hw_info.get('os_id') or '?'}/{hw_info.get('os_variant_id') or '-'}"
        decky.logger.info(
            f"[HyperLED] Detected hardware: {hw_info.get('device_name')} "
            f"(id={hw_info.get('device_id')}, form_factor={hw_info.get('form_factor')}, "
            f"internal_panel={hw_info.get('has_internal_panel')}, "
            f"battery={hw_info.get('has_battery')}, "
            f"dmi='{dmi_vendor}'/'{dmi_model}', os={os_label})"
        )

        docked = (
            True
            if not hw_info.get("drm_available", False)
            else (
                (not hw_info.get("has_internal_panel", False))
                or bool(hw_info.get("external_connected", False))
            )
        )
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
            if (
                hyperhdr_was_running
                and self._is_local_host(self.config.get("host", "127.0.0.1"))
                and not self._rpc_secret
            ):
                decky.logger.info(
                    "[HyperLED] Restarting legacy HyperHDR process without HYPERLED_RPC_SECRET to activate headless v2 runtime"
                )
                try:
                    await self.stop_hyperhdr()
                    await self.start_hyperhdr()
                    hyperhdr_was_running = False
                except Exception as e:
                    decky.logger.error(
                        f"[HyperLED] Failed restarting legacy HyperHDR daemon: {e}"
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

        if (not hw_info.get("drm_available", False)) or hw_info.get("has_internal_panel", True):
            self._dock_monitor_task = asyncio.create_task(self._dock_monitor_loop())
        else:
            decky.logger.debug(
                "[HyperLED] No internal panel detected; skipping DRM dock hotplug monitor"
            )
        self._cpu_monitor_task = asyncio.create_task(self._cpu_monitor_loop())
        await self._sync_profile_watcher_state()
        await self._start_web_and_tray_services()
        self._handle_startup_update_boot()
        self._update_startup_task = asyncio.create_task(self._startup_update_check_loop())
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

        if self._profile_watcher_task is not None:
            self._profile_watcher_task.cancel()
            await self._finish_task(self._profile_watcher_task, timeout=1.0)
            self._profile_watcher_task = None

        await self._cancel_led_test_task()
        await self._stop_video_tap(restore_bridge=False)
        await self._stop_web_and_tray_services()

        results = await asyncio.gather(
            self.quit_pipe(),
            self.stop_hyperhdr(),
            return_exceptions=True,
        )
        for label, result in zip(("bridge", "HyperHDR"), results):
            if isinstance(result, Exception):
                decky.logger.error(f"[HyperLED] Error stopping {label} during unload: {result}")


def _is_existing_backend_active() -> bool:
    """Return True if a Decky-managed HyperLED tray IPC socket is already listening."""
    import socket as _sock

    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    candidates = []
    if xdg:
        candidates.append(Path(xdg) / "hyperled" / "tray.sock")
    candidates.append(Path(f"/run/user/{os.getuid()}/hyperled/tray.sock"))
    candidates.append(Path(f"/tmp/hyperled-{os.getuid()}/tray.sock"))

    for cand in candidates:
        if not cand.exists():
            continue
        s = _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM)
        s.settimeout(0.8)
        try:
            s.connect(str(cand))
            s.sendall(b"STATUS\n")
            reply = s.recv(128).decode("utf-8", errors="replace")
            if reply.startswith("OK"):
                return True
        except OSError:
            pass
        finally:
            s.close()
    return False


async def _run_standalone_desktop() -> int:
    """Run HyperLED in standalone Desktop Mode when Decky Loader is unavailable."""
    import signal as _sig

    if _is_existing_backend_active():
        return 0

    plugin = Plugin()
    if not plugin.config.get("desktop_tray_icon", True):
        return 0

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_num in (_sig.SIGINT, _sig.SIGTERM):
        try:
            loop.add_signal_handler(sig_num, stop_event.set)
        except NotImplementedError:
            pass

    await plugin._main()
    sock_path = Path(plugin._tray_sock_path) if plugin._tray_sock_path else None
    own_sock_ino: int | None = None
    if sock_path is not None and sock_path.exists():
        try:
            own_sock_ino = os.lstat(sock_path).st_ino
        except OSError:
            own_sock_ino = None

    async def _watch_decky_takeover() -> None:
        """Yield cleanly if Decky Loader starts later and binds a new tray.sock."""
        if sock_path is None or own_sock_ino is None:
            return
        while not stop_event.is_set():
            await asyncio.sleep(5.0)
            try:
                cur_ino = os.lstat(sock_path).st_ino
                if cur_ino != own_sock_ino and _is_existing_backend_active():
                    decky.logger.info(
                        "[HyperLED] Decky Loader backend took over tray.sock; exiting standalone fallback"
                    )
                    stop_event.set()
                    return
            except FileNotFoundError:
                if _is_existing_backend_active():
                    stop_event.set()
                    return
            except OSError:
                pass

    takeover_task = asyncio.create_task(_watch_decky_takeover())
    try:
        await stop_event.wait()
    finally:
        takeover_task.cancel()
        try:
            await takeover_task
        except asyncio.CancelledError:
            pass
        if sock_path is not None and own_sock_ino is not None:
            try:
                if os.lstat(sock_path).st_ino != own_sock_ino:
                    # Do not unlink Decky Loader's newly bound tray.sock on exit.
                    plugin._tray_sock_path = ""
            except OSError:
                plugin._tray_sock_path = ""
        await plugin._unload()
    return 0


if __name__ == "__main__":
    if "--standalone-desktop" in sys.argv[1:] or "--standalone" in sys.argv[1:]:
        sys.exit(asyncio.run(_run_standalone_desktop()))


