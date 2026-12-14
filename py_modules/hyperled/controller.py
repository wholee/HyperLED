"""Platform-agnostic HyperLED controller composing all shared functional mixins.

Used directly by standalone Linux Desktop / Batocera entry points and
subclassed by Decky Loader's thin ``main.py`` wrapper (which mixes in
``UpdaterMixin`` and injects ``RuntimeHost.from_decky(decky)``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import socket
import threading
from pathlib import Path
from typing import Sequence

from .capabilities import (
    ensure_bridge_kms_capability,
    has_bridge_kms_capability,
)
from .config import ConfigDockMixin
from .constants import (
    DEFAULT_CONFIG,
    DEFAULT_JSONSERVER_PORT,
    HYPERHDR_APPIMAGE_FILENAME,
)
from .hyperhdr_rpc import HyperhdrRpcMixin
from .led_setup import LedSetupMixin
from .network_db import HyperhdrDatabaseMixin
from .processes import ProcessBridgeMixin
from .profile_watcher import ProfileWatcherMixin
from .profiles import ProfilesMixin
from .runtime import ALLOWED_PLATFORM_MODES, RuntimeHost
from .web_tray import WebTrayMixin


class HyperledController(
    HyperhdrDatabaseMixin,
    HyperhdrRpcMixin,
    LedSetupMixin,
    ProfilesMixin,
    ProfileWatcherMixin,
    ConfigDockMixin,
    ProcessBridgeMixin,
    WebTrayMixin,
):
    """Platform-agnostic HyperLED daemon controller driven by a ``RuntimeHost``."""

    def __init__(self, host: RuntimeHost | None = None):
        self.host: RuntimeHost = host if host is not None else RuntimeHost.from_standalone()

        # -----------------------
        # Core process tracking
        # -----------------------
        # Asyncio locks are left as None here and instantiated lazily in
        # _ensure_locks() once the event loop is running.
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
        self._hyperhdr_state_key: str | None = None
        self._live_applied_state: dict | None = None
        self._memory_db_state: dict | None = None

        # -----------------------
        # Directories
        # -----------------------
        self.plugin_dir = self.host.plugin_dir
        self.settings_dir = self.host.settings_dir
        self.runtime_dir = self.host.runtime_dir
        self.user_home = self.host.user_home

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

        # Ensure bundled binaries are executable; archive extraction or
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
            self.host.logger.debug(f"[HyperLED] AppImage ready: {appimage}")
        else:
            self.host.logger.error(f"[HyperLED] Bundled AppImage not found at {appimage}")

        if not self.bridge.exists():
            self.host.logger.error(f"[HyperLED] Bridge not found at {self.bridge}")
        else:
            os.chmod(self.bridge, 0o755)
            self._ensure_bridge_kms_capability()
            self.host.logger.debug("[HyperLED] Bridge ready")

        if self.tray.exists():
            try:
                os.chmod(self.tray, 0o755)
            except OSError:
                pass

    def _is_root_plugin(self) -> bool:
        """Return True if the controller is running with root privileges."""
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
        ensure_bridge_kms_capability(self.bridge, logger=self.host.logger)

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
        """Synchronize the host logger and attached handlers with ``debug_logging``."""
        level = logging.DEBUG if self._is_debug_logging_enabled() else logging.INFO
        try:
            self.host.logger.setLevel(level)
        except Exception:
            pass
        for handler in getattr(self.host.logger, "handlers", ()):
            try:
                handler.setLevel(level)
            except Exception:
                pass

    def _ensure_locks(self):
        """Lazily initialize all ``asyncio.Lock`` objects on the active event loop."""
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
        """Push the latest HyperHDR, bridge, and background-effect status to listeners."""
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
            await self.host.emit("hyperled_status_changed", payload)
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] Failed emitting status update: {e}")

    def _current_hyperhdr_state_key(self) -> str | None:
        """Return an identity key for the currently targeted HyperHDR instance."""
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
    # Controller lifecycle
    # ---------------------------------------------------

    async def _start_platform_hooks(self) -> None:
        """Extension point for platform-specific startup hooks (e.g. Decky updater)."""
        return None

    async def _main(self):
        """Startup hook: bootstrap DB, recover daemons, enforce dock policy, start watchers."""
        self._ensure_locks()
        self.host.logger.info(
            f"[HyperLED] Controller started (version={self.host.version}, "
            f"mode={self.host.platform_mode}, platform={self.host.platform_version}, "
            f"user={self.host.effective_user}, desktop_user={self.host.user})"
        )
        appimage = self._get_hyperhdr_appimage()
        self.host.logger.info(f"[HyperLED] HyperHDR binary in use: {appimage.name}")
        self.host.logger.debug(f"[HyperLED] Plugin dir: {self.plugin_dir}")
        self.host.logger.debug(f"[HyperLED] Settings dir: {self.settings_dir}")
        self.host.logger.debug(f"[HyperLED] Runtime dir: {self.runtime_dir}")
        self.host.logger.debug(f"[HyperLED] Active config: {json.dumps(self.config)}")

        # Re-attach to daemons that may still be running across a reload.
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
        self.host.logger.info(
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
        self.host.logger.debug(
            f"[HyperLED] Initial dock state: {'docked' if docked else 'undocked'} "
            f"(disable_when_undocked={disable_undocked})"
        )

        if disable_undocked and not docked:
            self.host.logger.info(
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
                self.host.logger.info(
                    "[HyperLED] Restarting legacy HyperHDR process without HYPERLED_RPC_SECRET to activate headless v2 runtime"
                )
                try:
                    await self.stop_hyperhdr()
                    await self.start_hyperhdr()
                    hyperhdr_was_running = False
                except Exception as e:
                    self.host.logger.error(
                        f"[HyperLED] Failed restarting legacy HyperHDR daemon: {e}"
                    )

            if self.config.get("autostart_hyperhdr", False) and not await self.status_running():
                self.host.logger.info("[HyperLED] Autostarting HyperHDR")
                try:
                    await self.start_hyperhdr()
                except Exception as e:
                    self.host.logger.error(f"[HyperLED] Autostart HyperHDR failed: {e}")
            elif hyperhdr_was_running:
                await self._apply_initial_profile_after_start(
                    trigger_foreground=False,
                )

            if self.config.get("autostart_bridge", False) and not await self.status_pipe():
                if self.config.get("autostart_hyperhdr", False) and not hyperhdr_was_running:
                    await asyncio.sleep(1.5)
                self.host.logger.info("[HyperLED] Autostarting bridge")
                try:
                    await self.start_pipe()
                except Exception as e:
                    self.host.logger.error(f"[HyperLED] Autostart bridge failed: {e}")

        if (not hw_info.get("drm_available", False)) or hw_info.get("has_internal_panel", True):
            self._dock_monitor_task = asyncio.create_task(self._dock_monitor_loop())
        else:
            self.host.logger.debug(
                "[HyperLED] No internal panel detected; skipping DRM dock hotplug monitor"
            )
        self._cpu_monitor_task = asyncio.create_task(self._cpu_monitor_loop())
        await self._sync_profile_watcher_state()
        await self._start_web_and_tray_services()
        await self._start_platform_hooks()
        await self._emit_status_update(force=True)

    async def _unload(self):
        """Teardown hook: cancel monitors and stop bridge + HyperHDR cleanly."""
        self._ensure_locks()
        if self._shutting_down:
            self.host.logger.warning(
                "[HyperLED] _unload called while already shutting down, skipping"
            )
            return
        self._shutting_down = True
        self.host.logger.info("[HyperLED] Controller unloading, stopping bridge and HyperHDR")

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
                self.host.logger.error(
                    f"[HyperLED] Error stopping {label} during unload: {result}"
                )


def is_existing_backend_active() -> bool:
    """Return True if an active HyperLED tray IPC socket is already listening."""
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    candidates = []
    if xdg:
        candidates.append(Path(xdg) / "hyperled" / "tray.sock")
    candidates.append(Path(f"/run/user/{os.getuid()}/hyperled/tray.sock"))
    candidates.append(Path(f"/tmp/hyperled-{os.getuid()}/tray.sock"))

    for cand in candidates:
        if not cand.exists():
            continue
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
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


async def run_standalone(
    host: RuntimeHost,
    *,
    controller_cls: type[HyperledController] = HyperledController,
    exit_if_tray_disabled: bool = False,
    watch_decky_takeover: bool = False,
) -> int:
    """Run ``HyperledController`` as a standalone Linux Desktop or Batocera daemon."""
    if watch_decky_takeover and is_existing_backend_active():
        return 0

    controller = controller_cls(host=host)
    if exit_if_tray_disabled and not controller.config.get("desktop_tray_icon", True):
        return 0

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_num in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig_num, stop_event.set)
        except NotImplementedError:
            pass

    await controller._main()
    sock_path = Path(controller._tray_sock_path) if controller._tray_sock_path else None
    own_sock_ino: int | None = None
    if sock_path is not None and sock_path.exists():
        try:
            own_sock_ino = os.lstat(sock_path).st_ino
        except OSError:
            own_sock_ino = None

    async def _watch_decky_takeover() -> None:
        if sock_path is None or own_sock_ino is None:
            return
        while not stop_event.is_set():
            await asyncio.sleep(5.0)
            try:
                cur_ino = os.lstat(sock_path).st_ino
                if cur_ino != own_sock_ino and is_existing_backend_active():
                    host.logger.info(
                        "[HyperLED] Decky Loader backend took over tray.sock; exiting standalone fallback"
                    )
                    stop_event.set()
                    return
            except FileNotFoundError:
                if is_existing_backend_active():
                    stop_event.set()
                    return
            except OSError:
                pass

    takeover_task = (
        asyncio.create_task(_watch_decky_takeover()) if watch_decky_takeover else None
    )
    try:
        await stop_event.wait()
    finally:
        if takeover_task is not None:
            takeover_task.cancel()
            try:
                await takeover_task
            except asyncio.CancelledError:
                pass
        if sock_path is not None and own_sock_ino is not None:
            try:
                if os.lstat(sock_path).st_ino != own_sock_ino:
                    controller._tray_sock_path = ""
            except OSError:
                controller._tray_sock_path = ""
        await controller._unload()
    return 0


def build_standalone_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hyperled",
        description="Run the HyperLED ambient-lighting controller in standalone mode.",
    )
    parser.add_argument(
        "--standalone",
        action="store_true",
        help="Run as a persistent standalone Linux service (e.g. systemd --user).",
    )
    parser.add_argument(
        "--standalone-desktop",
        action="store_true",
        help="Run as SteamOS Desktop Mode autostart fallback (yields to Decky Loader if active).",
    )
    parser.add_argument(
        "--plugin-dir",
        type=Path,
        default=None,
        help="Directory containing bin/ binaries and package.json.",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Directory containing settings.json and games/ profiles.",
    )
    parser.add_argument(
        "--runtime-dir",
        type=Path,
        default=None,
        help="Directory for HyperHDR SQLite DB and runtime sockets.",
    )
    parser.add_argument(
        "--platform-mode",
        choices=ALLOWED_PLATFORM_MODES,
        default="desktop",
        help="Runtime platform mode (default: desktop).",
    )
    return parser


def main_cli(
    argv: Sequence[str] | None = None,
    *,
    controller_cls: type[HyperledController] = HyperledController,
    default_plugin_dir: Path | None = None,
) -> int:
    args = build_standalone_arg_parser().parse_args(list(argv) if argv is not None else None)
    host = RuntimeHost.from_standalone(
        plugin_dir=args.plugin_dir or default_plugin_dir,
        settings_dir=args.config_dir,
        runtime_dir=args.runtime_dir,
        platform_mode=args.platform_mode,
    )
    is_desktop_fallback = bool(args.standalone_desktop and not args.standalone)
    return asyncio.run(
        run_standalone(
            host,
            controller_cls=controller_cls,
            exit_if_tray_disabled=is_desktop_fallback,
            watch_decky_takeover=is_desktop_fallback,
        )
    )
