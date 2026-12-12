"""Configuration management, UNIX socket hygiene, and Steam Deck dock detection.

This module defines :class:`ConfigDockMixin`, mixed into the main Decky
``Plugin`` class (see ``main.py``). It owns:

- Loading, normalizing, migrating, and atomically persisting ``settings.json``,
  plus mtime-based hot-reloading when users edit ``settings.json`` manually on
  disk while the plugin is running.
- Detecting stale HyperHDR UNIX domain sockets left behind by crashed daemons.
- Monitoring Linux DRM connectors via ``udevadm`` and ``/sys/class/drm`` to
  detect Steam Deck dock/undock transitions, debouncing hotplug event bursts,
  and automatically pausing/resuming HyperHDR and the capture bridge.
"""

import asyncio
import json
import math
import os
import socket
import stat
from pathlib import Path

import decky

from .constants import (
    ALLOWED_HYPERHDR_BUILDS,
    BRIDGE_CONFIG_KEYS,
    DEFAULT_CONFIG,
    MAX_FPS,
    MAX_HEIGHT,
    MAX_WIDTH,
    MIN_FPS,
)


class ConfigDockMixin:
    """Plugin mixin for ``settings.json`` management and dock-state automation."""

    # ---------------------------------------------------
    # Dock detection
    # ---------------------------------------------------

    @staticmethod
    def _is_internal_connector(connector_name: str) -> bool:
        """Return True for built-in panels and non-physical DRM connectors.

        Steam Deck's built-in screen appears as ``eDP-*`` (or ``DSI-*``/``LVDS-*``
        on other handhelds/laptops), while ``Virtual-*`` and ``Writeback-*`` are
        synthetic kernel connectors that must not be mistaken for external displays.
        """
        return connector_name.startswith(("eDP-", "DSI-", "LVDS-", "Virtual-", "Writeback-"))

    def _is_docked(self) -> bool:
        """Return True if an external display is connected or the device has no internal panel.

        Inspects ``/sys/class/drm/card*-*/status`` directly so detection works
        without X11/Wayland display-server dependencies. Fails open (returns True)
        when DRM sysfs is unavailable or on desktop/HTPC machines without an
        internal panel, preventing ``disable_when_undocked`` from permanently
        disabling services on non-handheld hardware.
        """
        drm_root = Path("/sys/class/drm")
        if not drm_root.exists():
            return True

        has_internal_panel = False
        has_external_connected = False
        try:
            for entry in drm_root.iterdir():
                name = entry.name
                # Only DRM connector directories look like "card0-DP-1" or "card0-eDP-1".
                if "-" not in name or not name.startswith("card"):
                    continue
                status_file = entry / "status"
                if not status_file.is_file():
                    continue
                connector = name.split("-", 1)[1]
                try:
                    status = status_file.read_text().strip().lower()
                except OSError:
                    continue

                if self._is_internal_connector(connector):
                    # Only real built-in panels mark the device as a handheld/laptop;
                    # Virtual/Writeback connectors are ignored for both flags.
                    if connector.startswith(("eDP-", "DSI-", "LVDS-")):
                        has_internal_panel = True
                elif status == "connected":
                    has_external_connected = True
        except OSError as e:
            decky.logger.warning(f"[HyperLED] Could not inspect DRM connectors: {e}")
            return True

        return (not has_internal_panel) or has_external_connected

    async def _stop_services_for_undock(self, record_resume: bool = True):
        """Stop HyperHDR and the capture bridge when undocked.

        When ``record_resume`` is True (an active docked -> undocked transition),
        records which services were running (or configured for autostart) so
        :meth:`_start_services_for_dock` can restore them upon re-docking.
        """
        pipe_running = await self.status_pipe()
        hyperhdr_running = await self.status_running()
        if record_resume:
            self._resume_bridge_on_dock = pipe_running or self.config.get("autostart_bridge", False)
            self._resume_hyperhdr_on_dock = hyperhdr_running or self.config.get("autostart_hyperhdr", False)

        if pipe_running or hyperhdr_running:
            decky.logger.info(
                f"[HyperLED] Undocked: stopping services (bridge={pipe_running}, hyperhdr={hyperhdr_running})"
            )
            # Stop both processes concurrently; use no-op sleeps for already-stopped
            # services to keep result positions aligned with the labels below.
            results = await asyncio.gather(
                self.quit_pipe() if pipe_running else asyncio.sleep(0),
                self.stop_hyperhdr() if hyperhdr_running else asyncio.sleep(0),
                return_exceptions=True,
            )
            for label, result in zip(("bridge", "HyperHDR"), results):
                if isinstance(result, Exception):
                    decky.logger.error(f"[HyperLED] Error stopping {label} on undock: {result}")

    async def _start_services_for_dock(self):
        """Start HyperHDR and/or the capture bridge after docking.

        Starts any service that was paused on undock or has its ``autostart_*``
        flag enabled, and clears the one-shot resume flags before launching.
        """
        want_hyperhdr = self._resume_hyperhdr_on_dock or self.config.get("autostart_hyperhdr", False)
        want_bridge = self._resume_bridge_on_dock or self.config.get("autostart_bridge", False)

        hyperhdr_was_running = await self.status_running()
        if want_hyperhdr and not hyperhdr_was_running:
            self._resume_hyperhdr_on_dock = False
            decky.logger.info("[HyperLED] Docked: starting HyperHDR")
            try:
                await self.start_hyperhdr()
            except Exception as e:
                decky.logger.error(f"[HyperLED] Docked HyperHDR start failed: {e}")

        if want_bridge and not await self.status_pipe():
            self._resume_bridge_on_dock = False
            # Give a freshly launched HyperHDR daemon time to bind its FlatBuffers/UNIX
            # socket before the capture bridge attempts its initial connection.
            if want_hyperhdr and not hyperhdr_was_running:
                await asyncio.sleep(1.5)
            decky.logger.info("[HyperLED] Docked: starting bridge")
            try:
                await self.start_pipe()
            except Exception as e:
                decky.logger.error(f"[HyperLED] Docked bridge start failed: {e}")

    async def _handle_dock_state_change(self, delay: float = 0.5):
        """Re-evaluate dock state after a debounce delay and pause/resume services.

        Tracks ``self._was_docked`` across transitions:
        - ``None -> False`` (booted undocked): stops services without setting
          resume flags from running state, unless autostart is enabled.
        - ``True -> False`` (actively undocked): stops services and remembers
          which ones to resume on re-dock.
        - ``False -> True`` (actively re-docked): restores previously paused
          or autostart services.
        """
        try:
            if delay > 0:
                await asyncio.sleep(delay)
            if self._shutting_down:
                return

            docked = self._is_docked()
            prev_docked = self._was_docked
            self._was_docked = docked

            if prev_docked is None or docked != prev_docked:
                decky.logger.info(
                    f"[HyperLED] Dock state changed: {'docked' if docked else 'undocked'}"
                )

            if not self.config.get("disable_when_undocked", False):
                return

            if not docked:
                await self._stop_services_for_undock(record_resume=(prev_docked is True))
            elif prev_docked is False and docked:
                await self._start_services_for_dock()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            decky.logger.error(f"[HyperLED] Dock state evaluation error: {e}")

    def _schedule_dock_check(self, delay: float = 0.5):
        """Schedule a debounced dock-state check, cancelling any pending one.

        HDMI/DisplayPort hotplugs typically emit a burst of kernel DRM ``change``
        events while EDID negotiation and mode-setting settle; cancelling the
        previous timer ensures we only inspect sysfs once the burst subsides.
        """
        if self._dock_debounce_task is not None and not self._dock_debounce_task.done():
            self._dock_debounce_task.cancel()
        self._dock_debounce_task = asyncio.create_task(self._handle_dock_state_change(delay))

    async def _dock_monitor_loop(self):
        """Long-running background loop watching kernel DRM udev events for hotplugs.

        Spawns ``udevadm monitor --kernel --subsystem-match=drm`` and schedules a
        debounced dock check on every ``change`` event. Automatically restarts
        the monitor after a 2-second backoff if ``udevadm`` exits unexpectedly.
        """
        while not self._shutting_down:
            proc = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    "udevadm",
                    "monitor",
                    "--kernel",
                    "--subsystem-match=drm",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                self._dock_monitor_proc = proc
                decky.logger.info("[HyperLED] DRM udev monitor started")

                while not self._shutting_down:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    if b"change" in line:
                        self._schedule_dock_check(delay=0.5)

            except asyncio.CancelledError:
                break
            except Exception as e:
                decky.logger.error(f"[HyperLED] DRM udev monitor error: {e}")
            finally:
                if proc is not None:
                    await self._terminate_proc(proc, "udevadm", timeout=1.0)
                    if self._dock_monitor_proc is proc:
                        self._dock_monitor_proc = None

            if not self._shutting_down:
                await asyncio.sleep(2.0)

    # ---------------------------------------------------
    # Socket verification
    # ---------------------------------------------------

    @staticmethod
    def _probe_unix_socket(sock_path_str: str) -> tuple[bool, str | None]:
        """Return ``(is_stale, warning_msg)`` for an existing UNIX socket path.

        Attempts a short-timeout ``connect()``: ``ConnectionRefusedError`` or
        ``FileNotFoundError`` means no process is listening on the socket file
        (stale), whereas a successful connect means an active server owns it.
        """
        test_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        test_sock.settimeout(0.5)
        try:
            test_sock.connect(sock_path_str)
            return False, None
        except (ConnectionRefusedError, FileNotFoundError):
            return True, None
        except OSError as e:
            return False, str(e)
        finally:
            test_sock.close()

    async def _resolve_stale_socket(self):
        """Remove a leftover UNIX domain socket file if no HyperHDR process owns it.

        Uses ``os.lstat`` + ``S_ISSOCK`` so regular files or symlinks are never
        deleted, probes connectivity in a worker thread, and double-checks
        ``status_running()`` before unlinking to avoid racing a starting daemon.
        """
        socket_path_str = str(self.config.get("socket_path", "")).strip()
        if not socket_path_str:
            return

        sock_path = Path(socket_path_str)

        try:
            st = os.lstat(sock_path)
        except FileNotFoundError:
            return
        except OSError as e:
            decky.logger.warning(f"[HyperLED] Could not inspect socket path {sock_path}: {e}")
            return

        if not stat.S_ISSOCK(st.st_mode):
            decky.logger.warning(
                f"[HyperLED] Path {sock_path} exists but is not a socket; leaving untouched"
            )
            return

        is_stale, err_msg = await asyncio.to_thread(self._probe_unix_socket, str(sock_path))
        if err_msg is not None:
            decky.logger.warning(f"[HyperLED] Socket check error on {sock_path}: {err_msg}")
            if not await self.status_running():
                is_stale = True
        elif not is_stale:
            decky.logger.debug(f"[HyperLED] Socket {sock_path} is active")

        if is_stale and not await self.status_running():
            try:
                sock_path.unlink(missing_ok=True)
                decky.logger.debug(f"[HyperLED] Removed stale socket file at {sock_path}")
            except OSError as e:
                decky.logger.error(f"[HyperLED] Failed to remove stale socket {sock_path}: {e}")

    # ---------------------------------------------------
    # Config
    # ---------------------------------------------------

    @staticmethod
    def _parse_int(value, min_val: int, max_val: int, name: str) -> int:
        """Parse an integer within ``[min_val, max_val]``, explicitly rejecting booleans."""
        if isinstance(value, bool):
            raise ValueError(f"{name} must be an integer")
        parsed = int(value)
        if not (min_val <= parsed <= max_val):
            raise ValueError(f"{name} must be between {min_val} and {max_val}")
        return parsed

    def _validate_config(self, cfg: dict) -> dict:
        """Validate and normalize a full plugin config dict against ``DEFAULT_CONFIG``.

        Transport/endpoint settings (``connection_type``, ``host``, ports, socket
        path, TCP timeouts) are intentionally pinned to ``DEFAULT_CONFIG`` so the
        plugin always talks to its managed local HyperHDR instance. Optional flags
        fall back to the currently loaded ``self.config`` values when omitted from
        partial UI payloads.
        """
        if not isinstance(cfg, dict):
            raise ValueError("Config payload must be an object")

        # Pin transport/endpoint fields to managed local defaults.
        connection_type = DEFAULT_CONFIG["connection_type"]
        host = DEFAULT_CONFIG["host"]
        port = DEFAULT_CONFIG["port"]
        json_rpc_port = DEFAULT_CONFIG["json_rpc_port"]
        socket_path = DEFAULT_CONFIG["socket_path"]
        tcp_startup_timeout = DEFAULT_CONFIG["tcp_startup_timeout"]
        tcp_runtime_timeout = DEFAULT_CONFIG["tcp_runtime_timeout"]
        fps = self._parse_int(cfg["fps"], MIN_FPS, MAX_FPS, "FPS")
        width = self._parse_int(cfg["width"], 1, MAX_WIDTH, "Width")
        height = self._parse_int(cfg["height"], 1, MAX_HEIGHT, "Height")
        per_profile_capture_resolution = bool(
            cfg.get(
                "per_profile_capture_resolution",
                self.config.get("per_profile_capture_resolution", False),
            )
        )

        exclude_steam_overlay = bool(
            cfg.get("exclude_steam_overlay", self.config["exclude_steam_overlay"])
        )
        desktop_mode_capture = bool(
            cfg.get("desktop_mode_capture", self.config.get("desktop_mode_capture", True))
        )
        raw_hyperhdr_build = str(
            cfg.get("hyperhdr_build", self.config.get("hyperhdr_build", "custom")) or "custom"
        ).strip().lower()
        if raw_hyperhdr_build not in ALLOWED_HYPERHDR_BUILDS:
            raise ValueError(
                f"hyperhdr_build must be one of {sorted(ALLOWED_HYPERHDR_BUILDS)}"
            )
        hyperhdr_build = raw_hyperhdr_build
        autostart_hyperhdr = bool(
            cfg.get("autostart_hyperhdr", self.config["autostart_hyperhdr"])
        )
        autostart_bridge = bool(
            cfg.get("autostart_bridge", self.config["autostart_bridge"])
        )
        disable_when_undocked = bool(
            cfg.get("disable_when_undocked", self.config["disable_when_undocked"])
        )
        always_send_bridge_data = bool(
            cfg.get("always_send_bridge_data", self.config["always_send_bridge_data"])
        )
        show_always_send_bridge_data = bool(
            cfg.get(
                "show_always_send_bridge_data",
                self.config.get("show_always_send_bridge_data", False),
            )
        )
        show_hdr_option = bool(
            cfg.get("show_hdr_option", self.config.get("show_hdr_option", False))
        )
        auto_hdr = bool(
            cfg.get("auto_hdr", self.config.get("auto_hdr", True))
        )
        debug_logging = bool(
            cfg.get("debug_logging", self.config.get("debug_logging", False))
        )
        auto_check_updates = bool(
            cfg.get("auto_check_updates", self.config["auto_check_updates"])
        )
        notify_updates = bool(
            cfg.get("notify_updates", self.config["notify_updates"])
        )

        raw_last_check = cfg.get("last_update_check", self.config["last_update_check"])
        if isinstance(raw_last_check, bool):
            last_update_check = float(self.config.get("last_update_check", 0.0) or 0.0)
        else:
            try:
                parsed_last_check = float(raw_last_check)
                if math.isfinite(parsed_last_check) and parsed_last_check >= 0.0:
                    last_update_check = parsed_last_check
                else:
                    last_update_check = 0.0
            except (TypeError, ValueError):
                last_update_check = 0.0

        available_update_version = str(
            cfg.get("available_update_version", self.config["available_update_version"])
            or ""
        ).strip()[:64]

        raw_update_url = str(
            cfg.get("available_update_url", self.config["available_update_url"]) or ""
        ).strip()[:1024]
        available_update_url = (
            raw_update_url if raw_update_url.startswith("https://") else ""
        )

        raw_boot_count = cfg.get("update_boot_count", self.config["update_boot_count"])
        if isinstance(raw_boot_count, bool):
            update_boot_count = int(self.config.get("update_boot_count", 0) or 0)
        else:
            try:
                parsed_boot_count = int(raw_boot_count)
                update_boot_count = max(0, parsed_boot_count)
            except (TypeError, ValueError):
                update_boot_count = 0

        raw_kms_monitor = str(
            cfg.get("kms_monitor", self.config.get("kms_monitor", "auto")) or "auto"
        ).strip()[:64] or "auto"
        if raw_kms_monitor.lower() == "next" or any(ch.isspace() for ch in raw_kms_monitor):
            kms_monitor = str(self.config.get("kms_monitor", "auto") or "auto").strip()[:64] or "auto"
            if kms_monitor.lower() == "next":
                kms_monitor = "auto"
        else:
            kms_monitor = raw_kms_monitor

        return {
            "connection_type": connection_type,
            "host": host,
            "port": port,
            "json_rpc_port": json_rpc_port,
            "socket_path": socket_path,
            "tcp_startup_timeout": tcp_startup_timeout,
            "tcp_runtime_timeout": tcp_runtime_timeout,
            "fps": fps,
            "width": width,
            "height": height,
            "per_profile_capture_resolution": per_profile_capture_resolution,
            "exclude_steam_overlay": exclude_steam_overlay,
            "desktop_mode_capture": desktop_mode_capture,
            "kms_monitor": kms_monitor,
            "hyperhdr_build": hyperhdr_build,
            "autostart_hyperhdr": autostart_hyperhdr,
            "autostart_bridge": autostart_bridge,
            "disable_when_undocked": disable_when_undocked,
            "always_send_bridge_data": always_send_bridge_data,
            "show_always_send_bridge_data": show_always_send_bridge_data,
            "show_hdr_option": show_hdr_option,
            "auto_hdr": auto_hdr,
            "debug_logging": debug_logging,
            "auto_check_updates": auto_check_updates,
            "notify_updates": notify_updates,
            "last_update_check": last_update_check,
            "available_update_version": available_update_version,
            "available_update_url": available_update_url,
            "update_boot_count": update_boot_count,
        }

    def _load_config(self):
        """Load ``settings.json`` on startup, migrating newly introduced keys if absent.

        Merges the on-disk JSON onto ``self.config`` defaults, validates all fields,
        records ``_config_file_mtime_ns`` for subsequent hot-reload detection, and
        writes back immediately if newer/advanced keys are missing so users editing
        ``settings.json`` manually can discover them.
        """
        if self.config_file.exists():
            decky.logger.debug(f"[HyperLED] Loading config from {self.config_file}")
            try:
                raw = self.config_file.read_text(encoding="utf-8")
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    merged = {**self.config, **loaded}
                    self.config = self._validate_config(merged)
                    self._apply_log_level()
                    try:
                        self._config_file_mtime_ns = self.config_file.stat().st_mtime_ns
                    except OSError:
                        pass
                    # Backfill newly added / advanced config keys onto disk on upgrade.
                    if (
                        "show_hdr_option" not in loaded
                        or "auto_hdr" not in loaded
                        or "show_always_send_bridge_data" not in loaded
                        or "debug_logging" not in loaded
                        or "per_profile_capture_resolution" not in loaded
                        or "hyperhdr_build" not in loaded
                    ):
                        self._save_config()
                    decky.logger.debug(f"[HyperLED] Config loaded successfully: {json.dumps(self.config)}")
                else:
                    decky.logger.warning("[HyperLED] Config file did not contain a dict, using defaults")
            except json.JSONDecodeError as e:
                decky.logger.error(f"[HyperLED] Config file is not valid JSON: {e}")
            except Exception as e:
                decky.logger.error(f"[HyperLED] Config load error: {e}")
        else:
            decky.logger.debug(f"[HyperLED] No config file found at {self.config_file}, writing defaults: {json.dumps(self.config)}")
            self._save_config()

    def _refresh_config_from_disk_if_modified(self) -> bool:
        """Reload ``settings.json`` if its nanosecond mtime changed since our last read/write.

        Allows power users to toggle hidden flags (e.g. ``show_hdr_option``,
        ``debug_logging``, ``hyperhdr_build``) by editing ``settings.json`` directly
        without restarting Decky. Invalid external edits are logged and ignored so
        the in-memory config stays intact.
        """
        if not self.config_file.exists():
            return False
        try:
            mtime_ns = self.config_file.stat().st_mtime_ns
        except OSError:
            return False
        if self._config_file_mtime_ns is not None and mtime_ns == self._config_file_mtime_ns:
            return False
        try:
            loaded = json.loads(self.config_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                old_build = self._get_hyperhdr_build()
                merged = {**self.config, **loaded}
                self.config = self._validate_config(merged)
                self._apply_log_level()
                self._config_file_mtime_ns = mtime_ns
                decky.logger.info(
                    f"[HyperLED] Reloaded externally modified config from {self.config_file}"
                )
                new_build = self._get_hyperhdr_build()
                if new_build != old_build:
                    new_appimage = self._get_hyperhdr_appimage(new_build)
                    decky.logger.info(
                        f"[HyperLED] HyperHDR build changed: {old_build} -> {new_build} ({new_appimage.name})"
                    )
                return True
        except Exception as e:
            decky.logger.warning(
                f"[HyperLED] Ignoring invalid external edit to {self.config_file}: {e}"
            )
        return False

    def _chown_to_user(self, path: Path | str, recursive: bool = False) -> None:
        """Ensure ``path`` is owned by the desktop user when running as root.

        In ``HyperLED-root.zip`` builds, ``main.py`` runs as ``root`` while
        user-space tools and manual edits run as the desktop user. Chowning
        settings/profile/token files before ``os.replace()`` prevents root-owned
        files from blocking unprivileged writes. Skipped when ``user_home`` is
        itself owned by ``0:0`` (e.g. root-only appliances or FAT/exFAT mounts).
        """
        if os.geteuid() != 0:
            return
        try:
            st = os.stat(self.user_home)
            uid, gid = st.st_uid, st.st_gid
            if uid == 0 and gid == 0:
                return
            os.chown(path, uid, gid)
            if recursive and os.path.isdir(path):
                for root_dir, dirs, files in os.walk(path):
                    for d_name in dirs:
                        os.chown(os.path.join(root_dir, d_name), uid, gid)
                    for f_name in files:
                        os.chown(os.path.join(root_dir, f_name), uid, gid)
        except OSError as e:
            decky.logger.debug(f"[HyperLED] chown {path} skipped: {e}")

    def _save_config(self):
        """Atomically persist ``self.config`` to ``settings.json`` via temp file + ``os.replace``.

        Updates ``_config_file_mtime_ns`` immediately afterward so our own writes
        are not misdetected as external edits by :meth:`_refresh_config_from_disk_if_modified`.
        """
        tmp_file = self.config_file.with_suffix(".tmp")
        try:
            data = json.dumps(self.config, indent=2)
            tmp_file.write_text(data, encoding="utf-8")
            self._chown_to_user(tmp_file)
            os.replace(tmp_file, self.config_file)
            try:
                self._config_file_mtime_ns = self.config_file.stat().st_mtime_ns
            except OSError:
                pass
            decky.logger.debug(f"[HyperLED] Config saved to {self.config_file}")
        except Exception as e:
            decky.logger.error(f"[HyperLED] Config save error: {e}")
            tmp_file.unlink(missing_ok=True)

    async def get_config(self):
        """Return a copy of the active config, hot-reloading external disk edits first.

        If an external edit disabled ``show_hdr_option``, immediately re-applies
        the active profile so HyperHDR clears HDR tone mapping instead of leaving
        it stuck on.
        """
        decky.logger.debug("[HyperLED] get_config called")
        prev_show_hdr = self._is_hdr_option_enabled()
        reloaded = await asyncio.to_thread(self._refresh_config_from_disk_if_modified)
        if reloaded and prev_show_hdr and not self._is_hdr_option_enabled():
            if await self._can_use_hyperhdr_rpc():
                active_id = (
                    self._active_game_app_id
                    if self._active_game_app_id
                    and self._game_profile_path(self._active_game_app_id).is_file()
                    else "default"
                )
                try:
                    await self.apply_game_profile(active_id)
                except Exception as e:
                    decky.logger.warning(
                        f"[HyperLED] Failed clearing HDR after show_hdr_option disabled: {e}"
                    )
        return dict(self.config)

    async def set_config(self, cfg):
        """Validate, persist, and apply runtime side effects for updated plugin settings.

        Refreshes any external disk edits first (so fields omitted by the UI are
        not clobbered), then applies targeted side effects only for keys that
        actually changed:
        - ``host`` / ``json_rpc_port`` / ``hyperhdr_build``: invalidate cached
          HyperHDR RPC/DB state (and restart HyperHDR if the build switched).
        - ``show_hdr_option`` turned off: re-apply active profile to disable HDR.
        - ``disable_when_undocked`` toggled while undocked: pause or resume services.
        - ``always_send_bridge_data`` toggled while LEDs are off: start or pause
          the capture bridge to match the new policy.
        - Any key in ``BRIDGE_CONFIG_KEYS``: reconfigure the running capture bridge.
        """
        self._ensure_locks()
        await asyncio.to_thread(self._refresh_config_from_disk_if_modified)
        decky.logger.debug(f"[HyperLED] set_config called with: {json.dumps(cfg, default=str)}")
        try:
            validated = self._validate_config(cfg)
        except (KeyError, TypeError, ValueError) as e:
            decky.logger.warning(f"[HyperLED] Config validation failed: {e}")
            raise Exception(f"Invalid config value: {e}")

        changed_fields = []
        for key in validated:
            old_val = self.config.get(key)
            new_val = validated[key]
            if old_val != new_val:
                changed_fields.append(key)
                decky.logger.debug(
                    f"[HyperLED] Config change: {key}: {old_val!r} -> {new_val!r}"
                )

        if not changed_fields:
            decky.logger.debug("[HyperLED] No config values changed")
        else:
            decky.logger.debug(
                f"[HyperLED] {len(changed_fields)} field(s) changed: {', '.join(changed_fields)}"
            )

        if "host" in changed_fields or "json_rpc_port" in changed_fields or "hyperhdr_build" in changed_fields:
            self._setconfig_unauth_logged = False
            self._reset_hyperhdr_runtime_state()

        bridge_changed = any(k in changed_fields for k in BRIDGE_CONFIG_KEYS)

        old_hyperhdr_build = self._get_hyperhdr_build()
        self.config.update(validated)
        if "debug_logging" in changed_fields:
            self._apply_log_level()
            decky.logger.info(
                f"[HyperLED] Debug logging {'enabled' if self._is_debug_logging_enabled() else 'disabled'}"
            )
        if "hyperhdr_build" in changed_fields:
            new_build = self._get_hyperhdr_build()
            new_appimage = self._get_hyperhdr_appimage(new_build)
            decky.logger.info(
                f"[HyperLED] HyperHDR build changed: {old_hyperhdr_build} -> {new_build} ({new_appimage.name})"
            )
        self._save_config()

        if self._shutting_down:
            decky.logger.debug("[HyperLED] Plugin shutting down, skipping runtime updates")
            return "saved"

        if "hyperhdr_build" in changed_fields and await self.status_running():
            decky.logger.info(
                f"[HyperLED] Restarting HyperHDR to apply build '{self._get_hyperhdr_build()}'"
            )
            try:
                await self.stop_hyperhdr()
                await self.start_hyperhdr()
            except Exception as e:
                decky.logger.error(
                    f"[HyperLED] Failed restarting HyperHDR after build change: {e}"
                )
                raise

        if "show_hdr_option" in changed_fields and not self._is_hdr_option_enabled():
            if await self._can_use_hyperhdr_rpc():
                active_id = (
                    self._active_game_app_id
                    if self._active_game_app_id
                    and self._game_profile_path(self._active_game_app_id).is_file()
                    else "default"
                )
                try:
                    await self.apply_game_profile(active_id)
                except Exception as e:
                    decky.logger.warning(
                        f"[HyperLED] Failed clearing HDR after show_hdr_option disabled: {e}"
                    )

        if "auto_hdr" in changed_fields:
            try:
                await self._sync_hdr_from_bridge_signal(self._bridge_hdr_detected)
            except Exception as e:
                decky.logger.warning(f"[HyperLED] Failed syncing HDR after auto_hdr toggle: {e}")

        if "disable_when_undocked" in changed_fields:
            docked = self._is_docked()
            self._was_docked = docked
            if self.config["disable_when_undocked"] and not docked:
                decky.logger.info("[HyperLED] disable_when_undocked enabled while undocked; stopping services")
                await self._stop_services_for_undock(record_resume=True)
            elif not self.config["disable_when_undocked"] and not docked:
                decky.logger.info("[HyperLED] disable_when_undocked disabled while undocked; resuming services")
                await self._start_services_for_dock()

        # When the active profile has LEDs turned off, the capture bridge is normally
        # paused unless always_send_bridge_data is enabled (e.g. for remote viewers
        # or keeping capture warm). Re-sync the bridge immediately on toggle.
        if "always_send_bridge_data" in changed_fields:
            target_id = (
                self._active_applied_profile
                or (self._active_game_app_id if self._active_game_app_id else "default")
            )
            try:
                profile = await self.get_game_profile(target_id)
                if profile.get("enabled", True) is False:
                    if self.config["always_send_bridge_data"]:
                        await self._sync_bridge_for_background_effect(
                            False,
                            target_id,
                            led_enabled=True,
                            force_start_when_disabled=True,
                        )
                    else:
                        await self._sync_bridge_for_background_effect(
                            True,
                            target_id,
                            led_enabled=False,
                        )
            except Exception as e:
                decky.logger.warning(
                    f"[HyperLED] Failed syncing bridge for always_send_bridge_data change: {e}"
                )

        if bridge_changed:
            decky.logger.debug(
                "[HyperLED] Bridge-relevant settings changed, checking if bridge needs reconfiguration"
            )
            await self._reconfigure_running_bridge()
        else:
            decky.logger.debug("[HyperLED] No bridge-relevant settings changed, skipping reconfigure")

        return "saved"

