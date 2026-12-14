"""Subprocess lifecycle, CPU monitoring, and bridge IPC mixin for HyperLED.

``ProcessBridgeMixin`` is composed into ``Plugin`` in ``main.py`` and owns the
runtime management of the two child daemons:

1. **HyperHDR daemon** (bundled AppImage): pre-start SQLite profile sync,
   privilege-dropped execution in its own session/process group, log streaming,
   unexpected-exit watching, and post-start live RPC profile synchronization.
2. **``hyperled-bridge``** (Gamescope/KMS screen capture client): startup,
   two-tier stop (``PAUSE`` via Unix control socket vs full ``QUIT``), live
   reconfiguration via ``RESUME``, and a connectivity watchdog that pauses the
   bridge if HyperHDR stays unreachable for 3 minutes.

It also handles process recovery across Decky plugin reloads (attaching to
already-running PIDs via ``psutil``) and 1 Hz process-tree ``/proc`` CPU usage
sampling with a 30-second rolling average.
"""

import asyncio
import json
import os
import pwd
import secrets
import signal
import stat
import time
from collections import deque
from pathlib import Path

from .proc_compat import psutil

from .constants import (
    ANSI_ESCAPE_RE,
    BRIDGE_BENIGN_ERROR_RE,
    BRIDGE_ERROR_LOG_RE,
    CPU_AVG_WINDOW_S,
    CPU_SAMPLE_INTERVAL_S,
    HYPERHDR_APPIMAGE_FILENAME,
    HYPERHDR_ERROR_LOG_RE,
    HYPERHDR_WARN_LOG_RE,
)
from .hardware import is_synthetic_drm_connector


class ProcessBridgeMixin:
    """Mixin managing HyperHDR and ``hyperled-bridge`` processes and IPC."""

    # ---------------------------------------------------
    # Shared process helpers
    # ---------------------------------------------------

    @staticmethod
    def _is_proc_alive(proc) -> bool:
        """Check liveness for either an ``asyncio.subprocess.Process`` or a recovered ``psutil.Process``.

        Recovered processes (attached via ``_recover_existing_process``) are
        ``psutil.Process`` handles rather than ``asyncio`` subprocess objects;
        zombies are treated as dead so callers do not attempt IPC against them.
        """
        if proc is None:
            return False

        if isinstance(proc, asyncio.subprocess.Process):
            return proc.returncode is None

        try:
            return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False

    async def _forward_process_logs(self, stream, tag: str):
        """Stream a child process's merged stdout/stderr into Decky's logger.

        Strips NUL bytes and ANSI escape sequences, then maps HyperHDR severity
        tags (``<ERROR>``/``<WARNING>``) and Bridge error keywords (ignoring
        benign counters like ``errors=0``) to matching ``self.host.logger`` levels.
        """
        try:
            while True:
                line = await stream.readline()
                if not line:
                    break
                msg = line.decode("utf-8", errors="replace").replace("\x00", "")
                msg = ANSI_ESCAPE_RE.sub("", msg).rstrip()
                if not msg:
                    continue
                if tag == "HyperHDR-Daemon":
                    if HYPERHDR_ERROR_LOG_RE.search(msg):
                        self.host.logger.error(f"[{tag}] {msg}")
                    elif HYPERHDR_WARN_LOG_RE.search(msg):
                        self.host.logger.warning(f"[{tag}] {msg}")
                    else:
                        self.host.logger.debug(f"[{tag}] {msg}")
                elif tag == "Bridge":
                    if BRIDGE_ERROR_LOG_RE.search(msg) and not BRIDGE_BENIGN_ERROR_RE.search(msg):
                        self.host.logger.warning(f"[{tag}] {msg}")
                    else:
                        self.host.logger.debug(f"[{tag}] {msg}")
                else:
                    self.host.logger.debug(f"[{tag}] {msg}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.host.logger.error(f"[HyperLED] {tag} log reader error: {e}")

    async def _watch_process_exit(self, proc, attr_name: str, stopping_attr: str, label: str, on_exit=None):
        """Wait for a child process to terminate and clear state on unexpected exit.

        Uses identity comparison (``getattr(self, attr_name) is proc``) so a
        late-finishing watcher from an older process instance cannot clobber a
        freshly started replacement. Intentional stops set ``stopping_attr`` or
        ``_shutting_down`` to suppress false crash warnings.
        """
        try:
            rc = await proc.wait()
            is_expected = self._shutting_down or getattr(self, stopping_attr, False)
            if getattr(self, attr_name) is proc:
                setattr(self, attr_name, None)
                if on_exit is not None:
                    on_exit()
                if not is_expected:
                    await self._emit_status_update()
            if not is_expected:
                self.host.logger.warning(f"[HyperLED] {label} exited unexpectedly with code {rc}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.host.logger.error(f"[HyperLED] {label} watcher error: {e}")

    @staticmethod
    def _send_signal_to_proc(proc, sig: int, kill_pg: bool):
        """Deliver ``sig`` to a process or its entire process group.

        When ``kill_pg`` is True and ``proc`` is its own process-group leader
        (launched with ``start_new_session=True``), ``os.killpg`` signals the
        whole group. This is required for AppImages whose outer launcher spawns
        a FUSE-mounted ``hyperhdr`` child that would otherwise survive.
        """
        pid = proc.pid
        if kill_pg:
            try:
                if os.getpgid(pid) == pid:
                    os.killpg(pid, sig)
                    return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if sig == signal.SIGTERM:
            proc.terminate()
        else:
            proc.kill()

    async def _terminate_proc(self, proc, label: str, timeout: float = 3.0, kill_pg: bool = False):
        """Gracefully stop a process with ``SIGTERM``, escalating to ``SIGKILL`` on timeout.

        Supports both ``asyncio.subprocess.Process`` and ``psutil.Process``
        (offloading blocking ``psutil.Process.wait`` calls to a worker thread).
        """
        if not self._is_proc_alive(proc):
            return

        if isinstance(proc, asyncio.subprocess.Process):
            try:
                self._send_signal_to_proc(proc, signal.SIGTERM, kill_pg)
            except ProcessLookupError:
                return
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                self.host.logger.warning(f"[HyperLED] {label} did not exit after SIGTERM, forcing kill")
                try:
                    self._send_signal_to_proc(proc, signal.SIGKILL, kill_pg)
                except ProcessLookupError:
                    return
                await proc.wait()
            return

        try:
            self._send_signal_to_proc(proc, signal.SIGTERM, kill_pg)
            try:
                await asyncio.to_thread(proc.wait, timeout)
            except psutil.TimeoutExpired:
                self.host.logger.warning(f"[HyperLED] {label} did not exit after SIGTERM, forcing kill")
                try:
                    self._send_signal_to_proc(proc, signal.SIGKILL, kill_pg)
                except psutil.NoSuchProcess:
                    return
                try:
                    await asyncio.to_thread(proc.wait, 2)
                except (psutil.NoSuchProcess, psutil.TimeoutExpired):
                    pass
        except psutil.NoSuchProcess:
            pass

    @staticmethod
    async def _finish_task(task, timeout: float = 1.0):
        """Await a background task briefly, then cancel and drain it if still running."""
        if task is None:
            return
        if not task.done():
            try:
                await asyncio.wait_for(task, timeout=timeout)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    # ---------------------------------------------------
    # Process recovery & private FlatBuffers IPC socket
    # ---------------------------------------------------

    @staticmethod
    def _read_proc_environ(pid: int) -> dict[str, str]:
        """Read NUL-delimited environment variables from ``/proc/<pid>/environ``."""
        try:
            raw = Path(f"/proc/{int(pid)}/environ").read_bytes()
        except OSError:
            return {}
        env_map: dict[str, str] = {}
        for entry in raw.split(b"\x00"):
            if b"=" not in entry:
                continue
            key_b, val_b = entry.split(b"=", 1)
            key = key_b.decode("utf-8", errors="ignore").strip()
            if key:
                env_map[key] = val_b.decode("utf-8", errors="replace")
        return env_map

    def _resolve_private_flatbuf_socket_path(self) -> str:
        """Ensure a ``0o700`` user-owned directory exists and return the private FlatBuffers socket path."""
        uid, gid, _, _ = self._resolve_user_identity()
        runtime_dir = self._resolve_runtime_dir(uid)
        sock_dir = (
            runtime_dir / "hyperled"
            if runtime_dir is not None
            else Path(f"/tmp/hyperled-{uid}")
        )
        if sock_dir.is_symlink():
            raise RuntimeError(f"Refusing symlinked socket directory: {sock_dir}")
        sock_dir.mkdir(parents=True, exist_ok=True)
        st = os.lstat(sock_dir)
        if not stat.S_ISDIR(st.st_mode):
            raise RuntimeError(f"Socket parent path is not a directory: {sock_dir}")
        if os.geteuid() == 0 and (uid != 0 or gid != 0):
            try:
                os.chown(sock_dir, uid, gid)
            except OSError:
                pass
        try:
            os.chmod(sock_dir, 0o700)
        except OSError:
            pass
        return str(sock_dir / "hyperhdr-flatbuf.sock")

    def _get_active_flatbuf_socket_path(self) -> str:
        """Return the active private FlatBuffers UNIX socket path for local HyperHDR."""
        if getattr(self, "_flatbuf_socket_path", ""):
            return self._flatbuf_socket_path
        if self._is_local_host(self.config.get("host", "127.0.0.1")):
            try:
                self._flatbuf_socket_path = self._resolve_private_flatbuf_socket_path()
                return self._flatbuf_socket_path
            except Exception as e:
                self.host.logger.warning(
                    f"[HyperLED] Failed resolving private FlatBuffers socket directory: {e}"
                )
        return str(self.config.get("socket_path") or "/tmp/hyperhdr-domain")

    def _recover_existing_process(self):
        """Scan running processes on startup to re-attach to surviving daemons.

        If Decky reloads the plugin without cleanly unloading it, HyperHDR or
        ``hyperled-bridge`` may still be running. HyperHDR is matched either by
        the AppImage wrapper filename or by the FUSE-mounted ``/tmp/.mount_*``
        inner binary running with this plugin's ``--userdata`` directory, and
        its ``HYPERLED_RPC_SECRET`` and ``HYPERLED_FLATBUF_UNIX_SOCKET``
        variables are recovered from ``/proc/<pid>/environ``.
        One-shot bridge CLI control invocations (``-P``, ``-R``, ``-S``, ``-q``) are
        excluded so we only attach to the resident bridge daemon.
        """
        self.host.logger.debug("[HyperLED] Checking existing processes")
        userdata_str = str(self.hyperhdr_dir)

        for proc in psutil.process_iter(["pid", "cmdline", "status"]):
            try:
                if proc.info.get("status") == psutil.STATUS_ZOMBIE:
                    continue
                cmdline = proc.info.get("cmdline")
                if not cmdline:
                    continue

                exe_name = Path(cmdline[0]).name

                has_matching_userdata = (
                    userdata_str in cmdline
                    or any(arg.startswith(f"--userdata={userdata_str}") for arg in cmdline[1:])
                )

                is_matching_hyperhdr = (
                    exe_name == HYPERHDR_APPIMAGE_FILENAME
                    or (
                        exe_name == "hyperhdr"
                        and (
                            "/tmp/.mount_" in cmdline[0]
                            or "/tmp/appimage_extracted_" in cmdline[0]
                            or has_matching_userdata
                        )
                    )
                ) and (has_matching_userdata or exe_name == HYPERHDR_APPIMAGE_FILENAME)

                if is_matching_hyperhdr:
                    if not self.hyperhdr_proc:
                        self.host.logger.info(
                            f"[HyperLED] Attached to existing process PID {proc.pid}"
                        )
                        self.hyperhdr_proc = psutil.Process(proc.pid)
                    if not self._rpc_secret or not self._flatbuf_socket_path:
                        proc_env = self._read_proc_environ(proc.pid)
                        secret = str(proc_env.get("HYPERLED_RPC_SECRET") or "").strip()
                        fb_sock = str(proc_env.get("HYPERLED_FLATBUF_UNIX_SOCKET") or "").strip()
                        if len(secret) > 36 and not self._rpc_secret:
                            self._rpc_secret = secret
                        if fb_sock and not self._flatbuf_socket_path:
                            self._flatbuf_socket_path = fb_sock

                if (
                    not self.pipe_proc
                    and exe_name == self.bridge.name
                    and not any(flag in cmdline[1:] for flag in ("-P", "-R", "-S", "-q"))
                ):
                    self.host.logger.info(
                        f"[HyperLED] Attached to existing bridge PID {proc.pid}"
                    )
                    self.pipe_proc = psutil.Process(proc.pid)
                    self.pipe_active = True

            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        if not self.hyperhdr_proc:
            self.host.logger.debug("[HyperLED] No existing HyperHDR process found")

    # ---------------------------------------------------
    # HyperHDR control
    # ---------------------------------------------------

    async def start_hyperhdr(self):
        """Frontend RPC: start the local HyperHDR daemon and apply the initial profile.

        ``_hyperhdr_lock`` is released before ``_apply_initial_profile_after_start``
        because profile application acquires ``_profile_apply_lock`` and may
        invoke status/restart helpers, avoiding lock-order inversion.
        """
        self._ensure_locks()
        async with self._hyperhdr_lock:
            result = await self._start_hyperhdr_locked()
        if result == "HyperHDR started":
            await self._apply_initial_profile_after_start()
            if await self.status_pipe():
                await self._reconfigure_running_bridge()
        return result

    def _prepare_hyperhdr_db_before_start(self) -> tuple[dict, dict]:
        """Sync the initial target profile into HyperHDR's SQLite DB before launching the daemon.

        Writing the target profile (active game or Master default) to disk
        before exec prevents HyperHDR from booting with stale DB settings and
        needing an immediate restart. Returns ``(boot_live_state, boot_mem_state)``
        snapshots that seed the profile diff cache: ``boot_live_state`` assumes
        ``enabled=True``, ``hdr=False``, and ``backgroundEffect.enable=False``
        so post-start RPC reconciles live-only runtime states (LEDDEVICE off,
        HDR LUT loading, and priority-240 background effects).
        """
        target_id = self._resolve_active_profile_id()

        target_path = self._game_profile_path(target_id)
        default_data = self._read_default_profile_raw()
        master_fg = self._extract_master_foreground_effect(default_data)

        profile_data: dict | None = None
        if target_path.is_file():
            try:
                raw = json.loads(target_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    profile_data = raw
            except Exception as e:
                self.host.logger.warning(
                    f"[HyperLED] Could not read profile {target_path} before HyperHDR start: {e}"
                )
        elif isinstance(default_data, dict):
            profile_data = default_data

        if isinstance(profile_data, dict):
            led_enabled = profile_data.get("enabled", True) is not False
            color_cfg, sm_cfg, bb_cfg, bg_cfg = self._merge_sections(profile_data)
            fg_for_db = master_fg if led_enabled else {**master_fg, "enable": False}
            if led_enabled:
                self._apply_sections_to_hyperhdr_db(
                    color_cfg,
                    sm_cfg,
                    bb_cfg,
                    bg_cfg,
                    fg_for_db,
                    False,
                    False,
                    False,
                )
            else:
                existing_db = self._read_hyperhdr_sections_db()
                if existing_db is None:
                    def_c, def_s, def_b, _, def_bg = self._default_sections()
                    self._apply_sections_to_hyperhdr_db(
                        def_c,
                        def_s,
                        def_b,
                        def_bg,
                        fg_for_db,
                        False,
                        False,
                        False,
                    )
                else:
                    self._apply_sections_to_hyperhdr_db(
                        None,
                        None,
                        None,
                        None,
                        fg_for_db,
                        None,
                        False,
                        False,
                    )
        else:
            # Ensure SQLite DB has complete baseline rows so first live edit never triggers a spurious restart
            def_c, def_s, def_b, def_fg, def_bg = self._default_sections()
            with self._db_lock:
                conn = self._open_hyperhdr_db_locked()
                try:
                    if self._read_db_setting_locked(conn, "color", instance=0) is None:
                        self._write_db_setting_locked(conn, "color", def_c, instance=0)
                    if self._read_db_setting_locked(conn, "smoothing", instance=0) is None:
                        self._write_db_setting_locked(conn, "smoothing", def_s, instance=0)
                    if self._read_db_setting_locked(conn, "blackborderdetector", instance=0) is None:
                        self._write_db_setting_locked(conn, "blackborderdetector", def_b, instance=0)
                    if self._read_db_setting_locked(conn, "backgroundEffect", instance=0) is None:
                        self._write_db_setting_locked(conn, "backgroundEffect", def_bg, instance=0)
                    if self._read_db_setting_locked(conn, "foregroundEffect", instance=0) is None:
                        self._write_db_setting_locked(conn, "foregroundEffect", def_fg, instance=0)
                    conn.commit()
                finally:
                    conn.close()

        final_db = self._read_hyperhdr_sections_db()
        if final_db is not None:
            c_cfg, s_cfg, b_cfg, _, bg_c, db_hdr = final_db
        else:
            c_cfg, s_cfg, b_cfg, _, bg_c = self._default_sections()
            db_hdr = False

        boot_live_state = {
            "enabled": True,
            "hdr": False,
            "color": json.loads(json.dumps(c_cfg)),
            "smoothing": json.loads(json.dumps(s_cfg)),
            "blackborderdetector": json.loads(json.dumps(b_cfg)),
            "backgroundEffect": {**json.loads(json.dumps(bg_c)), "enable": False},
            "bg_priority_active": False,
        }
        boot_mem_state = {
            "boot_hdr_tone_mapping": bool(db_hdr),
            "db_hdr_tone_mapping": bool(db_hdr),
            "sparse_processing": bool(c_cfg.get("sparse_processing", False)),
            "smoothing": json.loads(json.dumps(s_cfg)),
            "blackborderdetector": json.loads(json.dumps(b_cfg)),
        }
        return boot_live_state, boot_mem_state

    async def _sync_post_start_live_rpc(
        self,
        target: dict,
        foreground_effect: dict | None = None,
    ) -> bool:
        """Apply any remaining post-boot live RPC states (LEDDEVICE off, HDR LUT, backgroundEffect, startup effect)."""
        fg_needed = bool(isinstance(foreground_effect, dict) and foreground_effect.get("enable"))
        post_diff = self._compute_profile_diff(
            self._live_applied_state,
            self._memory_db_state,
            target,
        )
        if not post_diff["any_changed"] and not fg_needed:
            self._live_applied_state = self._merge_live_applied_state(
                self._live_applied_state,
                target,
                bool(target["enabled"] and target["backgroundEffect"].get("enable")),
            )
            self._active_applied_profile = target["app_id"]
            return True

        for attempt in range(8):
            if self._shutting_down or not await self.status_running():
                return False
            rpc_res = await asyncio.to_thread(
                self._send_hyperhdr_json_rpc,
                target["color"] if post_diff["color_changed"] else None,
                target["blackborderdetector"] if post_diff["bb_changed"] else None,
                foreground_effect if fg_needed else None,
                None,
                None,
                bool(target["enabled"]),
                target["smoothing"] if post_diff["smoothing_changed"] else None,
                None,
                target["backgroundEffect"] if post_diff["bg_live_changed"] else None,
                None,
                None,
                bool(target["hdr"]) if post_diff["hdr_changed"] else None,
                None,
                post_diff,
            )
            if rpc_res.get("rpc_ok", False):
                self._live_applied_state = self._merge_live_applied_state(
                    self._live_applied_state,
                    target,
                    bool(target["enabled"] and target["backgroundEffect"].get("enable")),
                )
                self._active_applied_profile = target["app_id"]
                return True
            await asyncio.sleep(0.4)
        return False

    async def _apply_initial_profile_after_start(
        self,
        trigger_foreground: bool = True,
    ) -> None:
        """Apply the active game profile or Master settings default profile once HyperHDR RPC is ready."""
        target_id = self._resolve_active_profile_id()

        for attempt in range(8):
            if self._shutting_down or not await self.status_running():
                return
            try:
                res = await self.apply_game_profile(
                    target_id,
                    trigger_foreground=trigger_foreground,
                )
                if res.startswith("Applied "):
                    self.host.logger.debug(
                        f"[HyperLED] Applied startup profile '{target_id}' on attempt {attempt + 1}"
                    )
                    return
            except Exception as e:
                self.host.logger.warning(
                    f"[HyperLED] Startup profile apply attempt {attempt + 1} failed: {e}"
                )
            await asyncio.sleep(0.4)

        self.host.logger.warning(
            f"[HyperLED] Could not apply startup profile '{target_id}' after HyperHDR start"
        )

    async def _start_hyperhdr_locked(self):
        """Launch the selected HyperHDR AppImage (caller must hold ``_hyperhdr_lock``).

        Prepares the SQLite DB, clears stale FlatBuffers Unix sockets, drops
        privileges to the Steam Deck user when Decky runs as root (chowning
        ``self.hyperhdr_dir`` so HyperHDR can write its DB/logs), starts the
        AppImage in a new session for clean process-group teardown, and checks
        for immediate startup crashes after a 200 ms grace period.
        """
        self.host.logger.debug("[HyperLED] start_hyperhdr called")

        if self._shutting_down:
            self.host.logger.warning("[HyperLED] Ignoring start_hyperhdr during shutdown")
            return "Plugin shutting down"

        if await self.status_running():
            return "HyperHDR already running"

        appimage = self._get_hyperhdr_appimage()
        if not appimage.exists():
            raise FileNotFoundError(f"HyperHDR AppImage not found at {appimage}")
        try:
            os.chmod(appimage, 0o755)
        except OSError:
            pass

        await asyncio.to_thread(self._bootstrap_hyperhdr_database)
        boot_live_state, boot_mem_state = await asyncio.to_thread(
            self._prepare_hyperhdr_db_before_start
        )

        uid, gid, username, extra_groups = self._resolve_user_identity()
        runtime_dir = self._resolve_runtime_dir(uid)
        self._flatbuf_socket_path = self._resolve_private_flatbuf_socket_path()
        self._rpc_secret = secrets.token_hex(32)
        await self._resolve_stale_socket()

        env = {
            "HOME": str(self.user_home),
            "USER": str(self.host.user or username or "deck"),
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/bin/vendor_perl:/usr/bin/core_perl",
            "LANG": "en_US.UTF-8",
            "HYPERLED_RPC_SECRET": self._rpc_secret,
            "HYPERLED_FLATBUF_UNIX_SOCKET": self._flatbuf_socket_path,
        }
        if runtime_dir is not None:
            env["XDG_RUNTIME_DIR"] = str(runtime_dir)

        cmd = [
            str(appimage),
            "--userdata",
            str(self.hyperhdr_dir),
        ]

        try:
            self.host.logger.debug(f"[HyperLED] Launching {' '.join(cmd)}")

            popen_kwargs = {
                "cwd": str(self.hyperhdr_dir),
                "env": env,
                "stdout": asyncio.subprocess.PIPE,
                "stderr": asyncio.subprocess.STDOUT,
                # Start a new session so os.killpg tears down the AppImage
                # wrapper and its FUSE-mounted hyperhdr child together.
                "start_new_session": True,
            }
            if os.geteuid() == 0 and (uid != 0 or gid != 0):
                # Drop privileges to the desktop user owning user_home and
                # ensure the HyperHDR userdata directory is writable by them.
                try:
                    os.chown(self.hyperhdr_dir, uid, gid)
                    for root_dir, dirs, files in os.walk(self.hyperhdr_dir):
                        for d_name in dirs:
                            os.chown(os.path.join(root_dir, d_name), uid, gid)
                        for f_name in files:
                            os.chown(os.path.join(root_dir, f_name), uid, gid)
                except OSError as e:
                    self.host.logger.debug(f"[HyperLED] chown hyperhdr_dir skipped: {e}")
                popen_kwargs["user"] = uid
                popen_kwargs["group"] = gid
                if extra_groups is not None:
                    popen_kwargs["extra_groups"] = extra_groups

            async def _spawn_and_check(launch_kwargs: dict):
                p = await asyncio.create_subprocess_exec(*cmd, **launch_kwargs)
                await self._finish_task(self.hyperhdr_log_task)
                await self._finish_task(self.hyperhdr_watch_task)

                self._hyperhdr_stopping = False
                self._last_applied_fg = None
                self.hyperhdr_proc = p
                self.hyperhdr_log_task = asyncio.create_task(
                    self._forward_process_logs(p.stdout, "HyperHDR-Daemon")
                )
                self.hyperhdr_watch_task = asyncio.create_task(
                    self._watch_process_exit(
                        p, "hyperhdr_proc", "_hyperhdr_stopping", "HyperHDR"
                    )
                )

                # Briefly wait to catch immediate exec/FUSE/AppImage startup failures.
                await asyncio.sleep(0.4)
                return p

            proc = await _spawn_and_check(popen_kwargs)
            if proc.returncode is not None and str(appimage).endswith(".AppImage"):
                self.host.logger.warning(
                    f"[HyperLED] {appimage.name} exited immediately (rc={proc.returncode}); "
                    "retrying with APPIMAGE_EXTRACT_AND_RUN=1 (FUSE fallback)"
                )
                await self._finish_task(self.hyperhdr_log_task)
                await self._finish_task(self.hyperhdr_watch_task)
                self.hyperhdr_proc = None
                fallback_env = dict(env)
                fallback_env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
                fallback_kwargs = dict(popen_kwargs, env=fallback_env)
                proc = await _spawn_and_check(fallback_kwargs)

            if proc.returncode is not None:
                await self._finish_task(self.hyperhdr_log_task)
                await self._finish_task(self.hyperhdr_watch_task)
                self.hyperhdr_proc = None
                self._rpc_secret = ""
                self._reset_hyperhdr_runtime_state()
                raise RuntimeError(
                    f"HyperHDR exited immediately with code {proc.returncode}"
                )

            self._hyperhdr_state_key = f"local:{proc.pid}"
            self._live_applied_state = boot_live_state
            self._memory_db_state = boot_mem_state

            self.host.logger.info(
                f"[HyperLED] Started HyperHDR ({appimage.name}) PID {proc.pid}"
            )
            await self._emit_status_update()
            return "HyperHDR started"

        except Exception as e:
            self.host.logger.error(f"[HyperLED] Failed to start: {e}")
            raise

    async def stop_hyperhdr(self):
        """Frontend RPC: stop the local HyperHDR daemon."""
        self._ensure_locks()
        async with self._hyperhdr_lock:
            return await self._stop_hyperhdr_locked()

    async def _stop_hyperhdr_locked(self):
        """Terminate HyperHDR and drain its tasks (caller must hold ``_hyperhdr_lock``).

        Sets ``_hyperhdr_stopping = True`` around termination so the exit
        watcher knows the shutdown is intentional and does not log a crash.
        """
        self.host.logger.debug("[HyperLED] stop_hyperhdr called")

        if not await self.status_running():
            self._rpc_secret = ""
            self._reset_hyperhdr_runtime_state()
            await self._stop_video_tap(restore_bridge=True)
            return "HyperHDR not running"

        await self._stop_video_tap(restore_bridge=True)
        proc = self.hyperhdr_proc
        self._hyperhdr_stopping = True
        try:
            await self._terminate_proc(proc, "HyperHDR", timeout=5.0, kill_pg=True)
            self.hyperhdr_proc = None
            self._rpc_secret = ""
            self._reset_hyperhdr_runtime_state()
            await self._finish_task(self.hyperhdr_log_task)
            await self._finish_task(self.hyperhdr_watch_task)
            self.hyperhdr_log_task = None
            self.hyperhdr_watch_task = None
            await self._emit_status_update()
            return "HyperHDR stopped"
        except Exception as e:
            self.host.logger.error(f"[HyperLED] Stop error: {e}")
            raise
        finally:
            self._hyperhdr_stopping = False

    async def status_running(self):
        """Frontend RPC: return True if the local HyperHDR process is alive."""
        alive = self._is_proc_alive(self.hyperhdr_proc)
        if not alive:
            self.hyperhdr_proc = None
            if self._is_local_host(self.config.get("host", "127.0.0.1")):
                self._reset_hyperhdr_runtime_state()
        self.host.logger.debug(f"[HyperLED] status_running: {alive}")
        return alive

    # ---------------------------------------------------
    # Process CPU usage tracking
    # ---------------------------------------------------

    @staticmethod
    def _new_cpu_tracker() -> dict:
        """Create an empty per-service CPU sampling state dictionary."""
        return {
            "root_pid": None,
            "ps_cache": {},
            "prev_cpu_times": {},
            "last_sample_ts": None,
            "samples": deque(),
            "current_pct": None,
            "avg_30s_pct": None,
            "window_s": 0.0,
        }

    @staticmethod
    def _reset_cpu_tracker(tracker: dict) -> None:
        """Clear accumulated CPU samples when a process exits or changes PID."""
        tracker["root_pid"] = None
        tracker["ps_cache"].clear()
        tracker["prev_cpu_times"].clear()
        tracker["last_sample_ts"] = None
        tracker["samples"].clear()
        tracker["current_pct"] = None
        tracker["avg_30s_pct"] = None
        tracker["window_s"] = 0.0

    @staticmethod
    def _collect_process_tree_pids(root_pids: list[int]) -> dict[int, list[int]]:
        """Map each root PID to all PIDs in its descendant process tree.

        Built in a single ``/proc`` pass (``psutil.process_iter``) followed by
        DFS per root. Walking the full tree is essential for the HyperHDR
        AppImage because the outer launcher spawns FUSE and ``hyperhdr`` child
        processes that perform the actual CPU work.
        """
        children_by_ppid: dict[int, list[int]] = {}
        for proc in psutil.process_iter(["pid", "ppid"]):
            try:
                pid = proc.info.get("pid")
                ppid = proc.info.get("ppid")
                if pid is not None and ppid is not None:
                    children_by_ppid.setdefault(ppid, []).append(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        result: dict[int, list[int]] = {}
        for root_pid in root_pids:
            pids: list[int] = []
            seen: set[int] = set()
            stack = [root_pid]
            while stack:
                pid = stack.pop()
                if pid in seen:
                    continue
                seen.add(pid)
                pids.append(pid)
                stack.extend(children_by_ppid.get(pid, ()))
            result[root_pid] = pids
        return result

    def _sample_tracker_cpu(
        self,
        tracker: dict,
        proc,
        tree_pids: dict[int, list[int]],
        now: float,
    ) -> None:
        """Compute instantaneous and 30 s time-weighted CPU% across a process tree.

        Reuses cached ``psutil.Process`` handles in ``tracker['ps_cache']`` to
        avoid re-initializing process metadata every second. Deltas are summed
        over ``user + system`` CPU time for PIDs present in both the previous
        and current snapshots, so percentages are reported on a single-core
        scale (e.g. 100% = one full logical core). Sub-50 ms intervals are
        skipped to avoid division-by-near-zero spikes.
        """
        if not self._is_proc_alive(proc):
            self._reset_cpu_tracker(tracker)
            return

        root_pid = proc.pid
        if tracker["root_pid"] != root_pid:
            self._reset_cpu_tracker(tracker)
            tracker["root_pid"] = root_pid

        pids = tree_pids.get(root_pid, [root_pid])
        ps_cache = tracker["ps_cache"]
        new_times: dict[int, float] = {}
        for pid in pids:
            ps_proc = ps_cache.get(pid)
            if ps_proc is None:
                try:
                    ps_proc = psutil.Process(pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                ps_cache[pid] = ps_proc
            try:
                ct = ps_proc.cpu_times()
                new_times[pid] = float(ct.user) + float(ct.system)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                ps_cache.pop(pid, None)

        # Evict exited child PIDs from the handle cache.
        for stale_pid in list(ps_cache.keys()):
            if stale_pid not in new_times:
                ps_cache.pop(stale_pid, None)

        if tracker["last_sample_ts"] is None:
            # First sample establishes the baseline; delta is available on the next tick.
            tracker["prev_cpu_times"] = new_times
            tracker["last_sample_ts"] = now
            return

        dt = now - tracker["last_sample_ts"]
        if dt <= 0.05:
            return

        prev_times = tracker["prev_cpu_times"]
        cpu_delta = 0.0
        for pid, total_t in new_times.items():
            prev_t = prev_times.get(pid)
            if prev_t is not None:
                delta = total_t - prev_t
                if delta > 0.0:
                    cpu_delta += delta

        tracker["prev_cpu_times"] = new_times
        tracker["last_sample_ts"] = now

        # Maintain a sliding window of (timestamp, wall_dt, cpu_delta) tuples.
        samples = tracker["samples"]
        samples.append((now, dt, cpu_delta))
        while len(samples) > 1 and (now - samples[0][0]) >= CPU_AVG_WINDOW_S:
            samples.popleft()

        total_dt = sum(s[1] for s in samples)
        total_cpu = sum(s[2] for s in samples)
        tracker["current_pct"] = round(max(0.0, 100.0 * cpu_delta / dt), 1)
        tracker["window_s"] = round(min(CPU_AVG_WINDOW_S, total_dt), 1)
        tracker["avg_30s_pct"] = (
            round(max(0.0, 100.0 * total_cpu / total_dt), 1) if total_dt > 0.0 else None
        )

    def _sample_all_cpu(self) -> None:
        """Worker-thread entry point that samples both HyperHDR and bridge CPU trees."""
        hyperhdr_proc = self.hyperhdr_proc
        pipe_proc = self.pipe_proc
        root_pids: list[int] = []
        if self._is_proc_alive(hyperhdr_proc):
            root_pids.append(hyperhdr_proc.pid)
        if self._is_proc_alive(pipe_proc):
            root_pids.append(pipe_proc.pid)

        tree_pids = self._collect_process_tree_pids(root_pids) if root_pids else {}
        now = time.monotonic()

        with self._cpu_lock:
            self._sample_tracker_cpu(
                self._cpu_trackers["hyperhdr"], hyperhdr_proc, tree_pids, now
            )
            self._sample_tracker_cpu(
                self._cpu_trackers["bridge"], pipe_proc, tree_pids, now
            )

    async def _cpu_monitor_loop(self) -> None:
        """Background task sampling process-tree CPU usage every ``CPU_SAMPLE_INTERVAL_S``."""
        try:
            while not self._shutting_down:
                await asyncio.to_thread(self._sample_all_cpu)
                await asyncio.sleep(CPU_SAMPLE_INTERVAL_S)
        except asyncio.CancelledError:
            pass

    async def get_cpu_usage(self) -> dict:
        """Frontend RPC: return live HDR/SDR signal state plus current and 30 s average CPU% for HyperHDR and bridge."""
        hyperhdr_alive = self._is_proc_alive(self.hyperhdr_proc)
        bridge_alive = self._is_proc_alive(self.pipe_proc)
        bridge_st = await self._query_bridge_status() if bridge_alive else None
        source = str(bridge_st.get("source") or "") if bridge_st is not None else ""
        has_signal = bool(bridge_alive and bridge_st is not None and source and source != "none")
        signal: str | None = (
            ("HDR" if bool(bridge_st.get("hdr", False)) else "SDR")
            if has_signal and bridge_st is not None
            else None
        )
        bridge_paused = (
            bool(bridge_st.get("paused", not self.pipe_active))
            if bridge_st is not None
            else bool(bridge_alive and not self.pipe_active)
        )

        with self._cpu_lock:
            h_tracker = self._cpu_trackers["hyperhdr"]
            b_tracker = self._cpu_trackers["bridge"]
            if not hyperhdr_alive:
                self._reset_cpu_tracker(h_tracker)
            if not bridge_alive:
                self._reset_cpu_tracker(b_tracker)

            return {
                "signal": signal,
                "hyperhdr": {
                    "running": hyperhdr_alive,
                    "paused": False,
                    "current": h_tracker["current_pct"] if hyperhdr_alive else None,
                    "avg_30s": h_tracker["avg_30s_pct"] if hyperhdr_alive else None,
                    "window_s": h_tracker["window_s"] if hyperhdr_alive else 0.0,
                },
                "bridge": {
                    "running": bridge_alive,
                    "paused": bridge_paused,
                    "current": b_tracker["current_pct"] if bridge_alive else None,
                    "avg_30s": b_tracker["avg_30s_pct"] if bridge_alive else None,
                    "window_s": b_tracker["window_s"] if bridge_alive else 0.0,
                },
            }

    # ---------------------------------------------------
    # Pipe status & control
    # ---------------------------------------------------

    def _bridge_process_alive(self):
        if not self._is_proc_alive(self.pipe_proc):
            self.pipe_proc = None
            return False
        return True

    async def status_pipe(self):
        """Frontend RPC: return True if ``hyperled-bridge`` is alive and actively capturing (not paused)."""
        if not self._bridge_process_alive():
            self.pipe_active = False
            self.host.logger.debug("[HyperLED] status_pipe: bridge process not alive")
            return False
        self.host.logger.debug(f"[HyperLED] status_pipe: {self.pipe_active}")
        return self.pipe_active

    async def toggle_pipe(self):
        """Frontend RPC: pause the capture bridge if active, or start/resume it if stopped."""
        self._ensure_locks()
        async with self._pipe_lock:
            if self._shutting_down:
                self.host.logger.warning("[HyperLED] Ignoring toggle_pipe during shutdown")
                return "Plugin shutting down"
            is_running = await self.status_pipe()
            self.host.logger.debug(f"[HyperLED] toggle_pipe called, currently running: {is_running}")
            if is_running:
                return await self._stop_pipe_locked()
            return await self._start_pipe_locked()

    def _get_bridge_focus_appid(self) -> str:
        """Return the active numeric Steam AppID (uint64) or ``'0'`` if none is focused."""
        raw_id = str(self._active_game_app_id or "").strip()
        if raw_id.isdigit():
            val = int(raw_id)
            if 0 < val <= (1 << 64) - 1:
                return str(val)
        return "0"

    def _get_effective_bridge_appid(self) -> str:
        """Return the AppID to pass to Gamescope capture, or ``'0'`` when overlay exclusion is off."""
        if not self.config.get("exclude_steam_overlay", True):
            return "0"
        return self._get_bridge_focus_appid()

    def _get_effective_kms_monitor(self) -> str:
        """Return the active KMS monitor policy, falling back from ``internal`` when no panel exists."""
        kms_monitor = str(self.config.get("kms_monitor", "auto") or "auto").strip()
        if not kms_monitor or kms_monitor.lower() == "next" or any(ch.isspace() for ch in kms_monitor):
            return "auto"
        if kms_monitor.lower() == "internal" and not self._has_internal_panel():
            return "auto"
        return kms_monitor

    def _build_bridge_cfg_args(self):
        """Build the ``hyperled-bridge`` CLI flag list reflecting current plugin and profile config."""
        w, h = self._get_effective_capture_resolution()
        cfg_args = [
            "-w", str(w),
            "-h", str(h),
            "-f", str(int(self.config["fps"])),
            "-t", str(int(self.config["tcp_startup_timeout"])),
            "-T", str(int(self.config["tcp_runtime_timeout"])),
        ]

        appid = self._get_effective_bridge_appid()
        if appid != "0":
            cfg_args.extend(["-a", appid])

        allow_portal = (
            self.host.platform_mode == "desktop"
            and not self._is_desktop_capture_supported()
        )
        desktop_enabled = (
            (self._is_desktop_capture_supported() or allow_portal)
            and bool(self.config.get("desktop_mode_capture", True))
        )
        if not desktop_enabled:
            cfg_args.append("-D")

        # Decky and privileged/Batocera modes always use silent capture (KMS/X11)
        # and never prompt via portal; unprivileged Linux desktop mode omits -N so
        # hyperled-bridge can fall back to Wayland xdg-desktop-portal ScreenCast.
        if not allow_portal:
            cfg_args.append("-N")

        kms_monitor = self._get_effective_kms_monitor()
        if kms_monitor and kms_monitor.lower() not in ("auto", "next"):
            cfg_args.extend(["-m", kms_monitor])

        cfg_args.extend(["-H", self._desired_bridge_hdr_mode()])

        if self.config.get("connection_type") == "socket":
            cfg_args.extend(["-u", self._get_active_flatbuf_socket_path()])
        else:
            cfg_args.extend([
                "-i", str(self.config["host"]),
                "-p", str(int(self.config["port"])),
            ])
        self.host.logger.debug(f"[HyperLED] Built bridge args: {' '.join(cfg_args)}")
        return cfg_args

    async def _reconfigure_running_bridge(self, force: bool = False):
        """Push updated capture settings to a running bridge via ``RESUME`` (or restart on failure).

        Skips IPC when ``_build_bridge_cfg_args()`` matches ``_active_bridge_args``
        unless ``force=True``.
        """
        self._ensure_locks()
        async with self._pipe_lock:
            if not await self.status_pipe():
                return
            cfg_args = self._build_bridge_cfg_args()
            if not force and cfg_args == self._active_bridge_args:
                self.host.logger.debug(
                    "[HyperLED] Effective bridge args unchanged; skipping reconfigure"
                )
                return
            self.host.logger.debug(
                f"[HyperLED] Sending reconfigure to running bridge: {' '.join(cfg_args)}"
            )
            if not await self._run_bridge_ctl(self._build_bridge_resume_cmd()):
                self.host.logger.warning(
                    "[HyperLED] Bridge reconfigure failed, restarting bridge"
                )
                await self._quit_pipe_locked()
                await self._start_pipe_locked()
            else:
                self._active_bridge_args = list(cfg_args)
                if getattr(self, "_video_tap_active", False) and getattr(
                    self, "_video_tap_sock_path", ""
                ):
                    await self._send_bridge_ctl_socket(
                        f"SET unix_sock={self._video_tap_sock_path} dedup=0",
                        timeout=2.0,
                    )
                self.host.logger.info("[HyperLED] Bridge reconfigured successfully")

    def _resolve_user_identity(self) -> tuple[int, int, str, list[int] | None]:
        """Resolve ``(uid, gid, username, extra_groups)`` for the desktop user owning ``user_home``.

        Preserving supplementary groups (such as ``dialout``/``uucp`` for USB
        serial LED controllers and ``render``/``video`` for DRM nodes) is
        essential when dropping privileges from ``root`` on non-SteamOS Linux
        distributions (e.g. Bazzite, CachyOS, Arch, Fedora, Ubuntu).
        """
        st = os.stat(self.user_home)
        uid, gid = st.st_uid, st.st_gid
        username = ""
        extra_groups: list[int] | None = None
        try:
            pw_entry = pwd.getpwuid(uid)
            username = pw_entry.pw_name
            if hasattr(os, "getgrouplist"):
                extra_groups = os.getgrouplist(username, gid)
        except (KeyError, OSError):
            pass
        return uid, gid, username, extra_groups

    def _resolve_runtime_dir(self, uid: int) -> Path | None:
        """Return a valid existing ``XDG_RUNTIME_DIR`` for ``uid``, or ``None`` if absent.

        Avoids setting ``XDG_RUNTIME_DIR=/run/user/<uid>`` when that directory
        does not exist or is not writable (e.g. non-systemd, container, or
        root-only systems), ensuring both Python and ``hyperled-bridge``
        consistently fall back to ``/tmp``.
        """
        is_root = os.geteuid() == 0
        if not is_root:
            env_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
            if env_runtime:
                candidate = Path(env_runtime)
                if candidate.is_dir() and os.access(candidate, os.W_OK | os.X_OK):
                    return candidate
        user_runtime = Path(f"/run/user/{uid}")
        if user_runtime.is_dir() and (is_root or os.access(user_runtime, os.W_OK | os.X_OK)):
            return user_runtime
        env_runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
        if env_runtime:
            candidate = Path(env_runtime)
            if candidate.is_dir() and (is_root or os.access(candidate, os.W_OK | os.X_OK)):
                return candidate
        return None

    def _get_bridge_popen_kwargs(self):
        """Build subprocess kwargs for ``hyperled-bridge`` with Wayland/DBus env and dropped UID/GID.

        Probes ``/run/user/<uid>`` (when present) for ``gamescope-0`` (Game Mode)
        first, then ``wayland-0`` (Desktop Mode) to populate ``WAYLAND_DISPLAY``.
        Dropping root privileges to the desktop user lets the bridge connect to
        the user's compositor sockets while relying on ``cap_sys_admin+ep`` for
        silent KMS capture.
        """
        uid, gid, username, extra_groups = self._resolve_user_identity()
        runtime_dir = self._resolve_runtime_dir(uid)

        env = {
            "HOME": str(self.user_home),
            "USER": str(self.host.user or username or "deck"),
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/bin/vendor_perl:/usr/bin/core_perl",
            "LANG": "en_US.UTF-8",
        }
        if runtime_dir is not None:
            env["XDG_RUNTIME_DIR"] = str(runtime_dir)
            if (runtime_dir / "bus").exists():
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime_dir}/bus"
            for sock_name in ("gamescope-0", "wayland-0"):
                if (runtime_dir / sock_name).exists():
                    env["WAYLAND_DISPLAY"] = sock_name
                    break

        popen_kwargs = {
            "cwd": str(self.user_home),
            "env": env,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.STDOUT,
            "start_new_session": True,
        }

        if os.geteuid() == 0 and (uid != 0 or gid != 0):
            popen_kwargs["user"] = uid
            popen_kwargs["group"] = gid
            if extra_groups is not None:
                popen_kwargs["extra_groups"] = extra_groups

        return popen_kwargs

    def _get_bridge_ctl_socket_path(self) -> Path:
        """Return the bridge Unix control socket path (``$XDG_RUNTIME_DIR`` or ``/tmp`` fallback)."""
        st = os.stat(self.user_home)
        runtime_dir = self._resolve_runtime_dir(st.st_uid)
        if runtime_dir is not None:
            return runtime_dir / "hyperled-bridge.sock"
        return Path("/tmp/hyperled-bridge.sock")

    def _build_bridge_resume_cmd(self) -> str:
        """Format the line-oriented ``RESUME`` control-socket command for ``hyperled-bridge``.

        Wire format:
        ``RESUME <host> <port> <w> <h> <fps> <unix_sock_or_-> <startup_ms> <runtime_ms> <appid> <desktop_cap> <portal>``
        where ``unix_sock`` is ``'-'`` for TCP mode and the trailing ``0``
        disables xdg-desktop-portal prompts.
        """
        host = str(self.config.get("host") or "127.0.0.1")
        port = int(self.config.get("port", 19400))
        w, h = self._get_effective_capture_resolution()
        fps = int(self.config["fps"])
        if self.config.get("connection_type") == "socket":
            unix_arg = self._get_active_flatbuf_socket_path()
        else:
            unix_arg = "-"
        startup_ms = int(self.config["tcp_startup_timeout"])
        runtime_ms = int(self.config["tcp_runtime_timeout"])
        appid = self._get_effective_bridge_appid()
        desktop_cap = (
            1
            if (
                self._is_desktop_capture_supported()
                and bool(self.config.get("desktop_mode_capture", True))
            )
            else 0
        )
        kms_monitor = self._get_effective_kms_monitor()
        hdr_mode = self._desired_bridge_hdr_mode()
        return (
            f"RESUME {host} {port} {w} {h} {fps} {unix_arg} "
            f"{startup_ms} {runtime_ms} {appid} {desktop_cap} 0 {kms_monitor} {hdr_mode}"
        )

    def _can_hyperhdr_live_lut_hdr(self) -> bool:
        """Return True if the targeted HyperHDR instance supports live 3D LUT HDR toggling.

        The bundled HyperHDR build includes ``0002-flatbuffers-live-hdr-toggle.patch``
        and ``lut_lin_tables.3d.zst`` so ``videomodehdr`` activates LUT tone-mapping
        immediately at any time. Remote HyperHDR instances can toggle
        ``videomodehdr`` live only if they booted with ``hdrToneMapping=true``.
        """
        if self._is_local_host(self.config.get("host", "127.0.0.1")):
            return True
        if isinstance(self._memory_db_state, dict) and bool(
            self._memory_db_state.get("boot_hdr_tone_mapping", False)
        ):
            return True
        return False

    def _desired_bridge_hdr_mode(self, wants_hdr: bool | None = None) -> str:
        """Return the ``hyperled-bridge`` HDR policy (``passthrough``, ``auto``, or ``off``).

        When HyperHDR's own 3D LUT can be toggled live, the bridge stays in
        ``passthrough`` mode (reporting ``hdr=0|1`` to the plugin while leaving
        pixels untouched so tone-mapping is never applied twice). When targeting
        an unpatched or remote server without live LUT activation, tone-mapping
        is delegated directly to ``hyperled-bridge``'s GLES2 shader.
        """
        if self._can_hyperhdr_live_lut_hdr():
            return "passthrough"
        effective_wants_hdr = (
            bool(wants_hdr)
            if wants_hdr is not None
            else self._desired_active_hdr_tonemapping()
        )
        return "auto" if effective_wants_hdr else "off"

    async def set_bridge_hdr_mode(self, mode: str) -> dict:
        """Frontend/IPC RPC: set ``hyperled-bridge`` HDR mode (``passthrough``, ``auto``, ``on``, ``off``)."""
        clean = str(mode or "").strip().lower()
        if clean not in ("passthrough", "auto", "on", "off"):
            raise ValueError("HDR mode must be one of: passthrough, auto, on, off")
        reply = await self._send_bridge_ctl_socket(f"HDR {clean}", timeout=2.0)
        ok = bool(reply and reply.startswith("OK"))
        hdr_active = self._bridge_hdr_detected
        active_mode = clean
        if ok and reply:
            for part in reply[2:].strip().split():
                if part.startswith("hdr="):
                    hdr_active = part.split("=", 1)[1].strip() == "1"
                elif part.startswith("hdr_mode="):
                    active_mode = part.split("=", 1)[1].strip() or clean
        await self._emit_status_update(force=True)
        return {"ok": ok, "hdr": hdr_active, "hdr_mode": active_mode, "reply": reply or ""}

    async def set_bridge_verbose(self, enabled: bool) -> dict:
        """Frontend/IPC RPC: toggle live verbose logging on ``hyperled-bridge`` without restarting it."""
        flag = 1 if bool(enabled) else 0
        reply = await self._send_bridge_ctl_socket(f"VERBOSE {flag}", timeout=2.0)
        ok = bool(reply and reply.startswith("OK"))
        return {"ok": ok, "verbose": bool(flag), "reply": reply or ""}

    @staticmethod
    def _list_sysfs_drm_monitors() -> list[str]:
        """Enumerate connected physical DRM connectors from ``/sys/class/drm/card*-*``.

        Serves as a fallback/supplement to ``MONITORS`` IPC when ``hyperled-bridge``
        is stopped or when a connected panel's CRTC is temporarily powered down
        (such as ``eDP-1`` while docked in Gaming Mode). Prefixes ``cardN:`` only
        when multiple GPUs expose connected outputs with the same connector name.
        """
        drm_root = Path("/sys/class/drm")
        if not drm_root.exists():
            return []

        entries: list[tuple[str, str]] = []
        counts: dict[str, int] = {}
        try:
            for entry in sorted(drm_root.iterdir(), key=lambda p: p.name):
                name = entry.name
                if "-" not in name or not name.startswith("card"):
                    continue
                card_name, connector = name.split("-", 1)
                if not card_name[4:].isdigit() or not connector:
                    continue
                if is_synthetic_drm_connector(connector):
                    continue
                status_file = entry / "status"
                if not status_file.is_file():
                    continue
                try:
                    status = status_file.read_text(encoding="utf-8").strip().lower()
                except OSError:
                    continue
                if status != "connected":
                    continue
                entries.append((card_name, connector))
                counts[connector] = counts.get(connector, 0) + 1
        except OSError:
            return []

        result: list[str] = []
        for card_name, connector in entries:
            label = f"{card_name}:{connector}" if counts.get(connector, 0) > 1 else connector
            if label not in result:
                result.append(label)
        return result

    async def get_kms_monitors(self) -> list[str]:
        """Frontend RPC: list connected DRM/KMS monitor connectors from ``hyperled-bridge`` and sysfs."""
        monitors: list[str] = []
        reply = await self._send_bridge_ctl_socket("MONITORS", timeout=2.0)
        if reply and reply.startswith("OK"):
            raw = reply[2:].strip()
            if raw:
                for item in raw.split(","):
                    clean = item.strip()
                    if clean and clean not in monitors:
                        monitors.append(clean)

        sysfs_monitors = await asyncio.to_thread(self._list_sysfs_drm_monitors)
        for conn in sysfs_monitors:
            if conn not in monitors and not any(m.endswith(f":{conn}") for m in monitors):
                monitors.append(conn)
        return monitors

    async def set_kms_monitor(self, monitor: str) -> dict:
        """Frontend RPC: switch the active KMS monitor (``auto``, ``external``, ``internal``, ``next``, or connector)."""
        target = str(monitor or "auto").strip()[:64] or "auto"
        if any(ch.isspace() for ch in target):
            raise ValueError("Monitor policy must not contain whitespace")
        reply = await self._send_bridge_ctl_socket(f"MONITOR {target}", timeout=2.0)
        active = target
        switched = False
        if reply and reply.startswith("OK"):
            switched = True
            for part in reply[2:].strip().split():
                if part.startswith("monitor="):
                    active = part.split("=", 1)[1].strip() or target
        if target.lower() != "next":
            self.config["kms_monitor"] = target
            self._save_config()
        elif switched and active and active.lower() != "next":
            self.config["kms_monitor"] = active
            self._save_config()
        if switched and self.pipe_active:
            self._active_bridge_args = self._build_bridge_cfg_args()
        await self._emit_status_update(force=True)
        return {"ok": switched, "monitor": active, "reply": reply or ""}

    async def _send_bridge_ctl_socket(self, cmd_str: str, timeout: float = 5.0) -> str | None:
        """Send a single newline-delimited command to ``hyperled-bridge.sock`` and return its reply."""
        sock_path = self._get_bridge_ctl_socket_path()
        if not sock_path.exists():
            return None
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(sock_path)),
                timeout=timeout,
            )
            writer.write((cmd_str + "\n").encode("utf-8"))
            await asyncio.wait_for(writer.drain(), timeout=timeout)
            data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
            return data.decode("utf-8", errors="replace").strip()
        except asyncio.TimeoutError:
            self.host.logger.warning(f"[HyperLED] Bridge socket command '{cmd_str.split()[0]}' timed out")
            return None
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] Bridge socket command '{cmd_str.split()[0]}' failed: {e}")
            return None
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

    async def _run_bridge_ctl(self, cmd_str: str) -> bool:
        """Send a control command (``RESUME``/``PAUSE``/``QUIT``) and interpret its ``OK``/``ERR`` reply."""
        self.host.logger.debug(f"[HyperLED] Sending bridge socket command: {cmd_str.split()[0]}")
        resp = await self._send_bridge_ctl_socket(cmd_str, timeout=5.0)
        if resp is None:
            return False
        if resp:
            self.host.logger.debug(f"[Bridge] {resp}")
        if cmd_str.upper().startswith("QUIT"):
            # Bridge may close the socket immediately on QUIT with an empty reply.
            return not resp.startswith("ERR")
        return resp.startswith("OK")

    def _get_configured_bridge_target(self) -> str:
        if self.config.get("connection_type") == "socket":
            return f"unix:{self._get_active_flatbuf_socket_path()}"
        return f"{self.config.get('host', '')}:{int(self.config.get('port', 19400))}"

    async def _query_bridge_status(self) -> dict | None:
        """Query ``STATUS`` over the bridge control socket and parse ``key=value`` fields."""
        if not self._bridge_process_alive():
            return None

        try:
            resp = await self._send_bridge_ctl_socket("STATUS", timeout=5.0)
            if not resp:
                return None
            line = resp.splitlines()[0]
            if not line.startswith("OK"):
                return None
            result: dict = {
                "connected": False,
                "paused": False,
                "target": self._get_configured_bridge_target(),
                "source": "",
                "monitor": "",
                "res": "",
                "fps": int(self.config.get("fps", 30)),
                "sent_fps": 0.0,
                "path": "none",
                "hdr": False,
                "hdr_mode": "",
                "verbose": False,
            }
            for token in line.split()[1:]:
                if "=" not in token:
                    continue
                k, v = token.split("=", 1)
                if k == "connected":
                    result["connected"] = v == "1"
                elif k == "paused":
                    result["paused"] = v == "1"
                elif k == "target":
                    result["target"] = v
                elif k == "source":
                    result["source"] = v
                elif k == "monitor":
                    result["monitor"] = "" if v == "-" else v
                elif k == "res":
                    result["res"] = v
                elif k == "fps":
                    try:
                        result["fps"] = int(v)
                    except ValueError:
                        pass
                elif k == "sent_fps":
                    try:
                        result["sent_fps"] = float(v)
                    except ValueError:
                        pass
                elif k == "path":
                    result["path"] = v
                elif k == "hdr":
                    result["hdr"] = v == "1"
                elif k == "hdr_mode":
                    result["hdr_mode"] = v
                elif k == "verbose":
                    result["verbose"] = v == "1"
            return result
        except Exception:
            return None

    async def get_bridge_status(self) -> dict:
        """Frontend RPC: return bridge running/connected/paused state, active target, source, monitor, telemetry, and HDR state."""
        running = await self.status_pipe()
        target = self._get_configured_bridge_target()
        w, h = self._get_effective_capture_resolution()
        default_res = f"{w}x{h}"
        default_fps = int(self.config.get("fps", 30))
        if not self._bridge_process_alive():
            return {
                "running": False,
                "connected": False,
                "paused": False,
                "target": target,
                "source": "",
                "monitor": "",
                "res": default_res,
                "fps": default_fps,
                "sent_fps": 0.0,
                "path": "none",
                "hdr": False,
                "hdr_mode": "",
                "verbose": False,
            }
        st = await self._query_bridge_status()
        if st is None:
            return {
                "running": bool(running),
                "connected": False,
                "paused": not bool(running),
                "target": target,
                "source": "",
                "monitor": "",
                "res": default_res,
                "fps": default_fps,
                "sent_fps": 0.0,
                "path": "none",
                "hdr": False,
                "hdr_mode": "",
                "verbose": False,
            }
        is_paused = bool(st.get("paused", not running))
        is_active = not is_paused
        if (
            (self._pipe_lock is None or not self._pipe_lock.locked())
            and not self._shutting_down
            and self.pipe_active != is_active
        ):
            self.pipe_active = is_active
            if is_active and (
                self.bridge_connectivity_task is None
                or self.bridge_connectivity_task.done()
            ):
                self.bridge_connectivity_task = asyncio.create_task(
                    self._monitor_bridge_connectivity()
                )
        raw_target = str(st.get("target") or target)
        tap_sock = getattr(self, "_video_tap_sock_path", "")
        if tap_sock and raw_target == f"unix:{tap_sock}":
            raw_target = target
        return {
            "running": bool(is_active),
            "connected": bool(st.get("connected", False)),
            "paused": is_paused,
            "target": raw_target,
            "source": str(st.get("source") or ""),
            "monitor": str(st.get("monitor") or ""),
            "res": str(st.get("res") or default_res),
            "fps": int(st.get("fps", default_fps)),
            "sent_fps": float(st.get("sent_fps", 0.0)),
            "path": str(st.get("path") or "none"),
            "hdr": bool(st.get("hdr", False)),
            "hdr_mode": str(st.get("hdr_mode") or ""),
            "verbose": bool(st.get("verbose", False)),
        }

    async def _monitor_bridge_connectivity(self):
        """Watchdog that syncs live HDR transitions and auto-pauses after 3 min unreachable.

        Polls ``STATUS`` every 2 s. Tracks ``hdr=0|1`` transitions reported by
        ``hyperled-bridge`` (from PipeWire colorTransfer or DRM
        ``HDR_OUTPUT_METADATA``) to toggle HyperHDR's live HDR LUT (or bridge
        shader fallback) automatically when ``auto_hdr`` is enabled.
        """
        self._bridge_disconnected_since = None
        last_connected: bool | None = None
        first_poll = True
        try:
            while not self._shutting_down and self.pipe_active and self._bridge_process_alive():
                await asyncio.sleep(1.0 if first_poll else 2.0)
                first_poll = False
                if self._shutting_down or not self.pipe_active or not self._bridge_process_alive():
                    break
                st = await self._query_bridge_status()
                if st is not None and st.get("paused"):
                    self._bridge_disconnected_since = None
                    if self._bridge_hdr_detected:
                        self._bridge_hdr_detected = False
                        try:
                            await self._sync_hdr_from_bridge_signal(False)
                        except Exception as e:
                            self.host.logger.debug(f"[HyperLED] HDR reset on pause skipped: {e}")
                    if (
                        (self._pipe_lock is None or not self._pipe_lock.locked())
                        and not self._shutting_down
                    ):
                        self.pipe_active = False
                        await self._emit_status_update()
                        break
                    continue
                if st is None or st.get("source") == "none":
                    self._bridge_disconnected_since = None
                    if self._bridge_hdr_detected:
                        self._bridge_hdr_detected = False
                        try:
                            await self._sync_hdr_from_bridge_signal(False)
                        except Exception as e:
                            self.host.logger.debug(f"[HyperLED] HDR reset on idle skipped: {e}")
                    continue

                hdr_now = bool(st.get("hdr", False))
                hdr_changed = hdr_now != self._bridge_hdr_detected
                if hdr_changed:
                    self._bridge_hdr_detected = hdr_now
                    self.host.logger.info(
                        f"[HyperLED] Bridge HDR signal changed -> {'HDR' if hdr_now else 'SDR'} "
                        f"(source={st.get('source')}, hdr_mode={st.get('hdr_mode')})"
                    )
                    try:
                        await self._sync_hdr_from_bridge_signal(hdr_now)
                    except Exception as e:
                        self.host.logger.warning(f"[HyperLED] Auto-HDR sync failed: {e}")

                connected = bool(st.get("connected"))
                if last_connected is None or connected != last_connected or hdr_changed:
                    last_connected = connected
                    await self._emit_status_update(force=hdr_changed)
                if connected:
                    self._bridge_disconnected_since = None
                    continue
                now = time.monotonic()
                if self._bridge_disconnected_since is None:
                    self._bridge_disconnected_since = now
                elif now - self._bridge_disconnected_since >= 180.0:
                    target = st.get("target") or self._get_configured_bridge_target()
                    self.host.logger.warning(
                        f"[HyperLED] Bridge could not connect to {target} for more than 3 minutes, stopping Gamescope Capture"
                    )
                    asyncio.create_task(self.stop_pipe())
                    break
        except asyncio.CancelledError:
            pass
        finally:
            self._bridge_disconnected_since = None

    async def start_pipe(self):
        """Frontend RPC: start or resume ``hyperled-bridge``."""
        self._ensure_locks()
        async with self._pipe_lock:
            return await self._start_pipe_locked()

    async def _start_pipe_locked(self):
        """Start ``hyperled-bridge`` or resume a paused instance (caller must hold ``_pipe_lock``).

        If a paused bridge process is already resident, sends ``RESUME`` with
        the latest arguments for instant startup; falls back to full quit +
        re-exec if the control socket does not respond.
        """
        self.host.logger.debug("[HyperLED] start_pipe called")

        if self._shutting_down:
            self.host.logger.warning("[HyperLED] Ignoring start_pipe during shutdown")
            return "Plugin shutting down"

        if await self.status_pipe():
            return "Pipe already running"

        if not self.bridge.exists():
            raise FileNotFoundError(f"Bridge binary not found at {self.bridge}")

        cfg_args = self._build_bridge_cfg_args()

        if self._bridge_process_alive():
            if await self._run_bridge_ctl(self._build_bridge_resume_cmd()):
                self.pipe_active = True
                self._active_bridge_args = list(cfg_args)
                await self._finish_task(self.bridge_connectivity_task)
                self.bridge_connectivity_task = asyncio.create_task(
                    self._monitor_bridge_connectivity()
                )
                await self._emit_status_update()
                return "Pipe resumed"
            await self._quit_pipe_locked()

        cmd = [str(self.bridge), *cfg_args]

        try:
            self.host.logger.debug(f"[HyperLED] Launching {' '.join(cmd)}")

            popen_kwargs = self._get_bridge_popen_kwargs()
            proc = await asyncio.create_subprocess_exec(*cmd, **popen_kwargs)

            await self._finish_task(self.bridge_log_task)
            await self._finish_task(self.bridge_watch_task)

            def _clear_pipe_active():
                self.pipe_active = False
                self._active_bridge_args = None

            self._pipe_stopping = False
            self.pipe_proc = proc
            self.pipe_active = True
            self._active_bridge_args = list(cfg_args)
            self.bridge_log_task = asyncio.create_task(
                self._forward_process_logs(proc.stdout, "Bridge")
            )
            self.bridge_watch_task = asyncio.create_task(
                self._watch_process_exit(
                    proc, "pipe_proc", "_pipe_stopping", "Bridge", on_exit=_clear_pipe_active
                )
            )
            await self._finish_task(self.bridge_connectivity_task)
            self.bridge_connectivity_task = asyncio.create_task(
                self._monitor_bridge_connectivity()
            )

            # Briefly wait to catch immediate argument/compositor startup errors.
            await asyncio.sleep(0.15)
            if proc.returncode is not None:
                await self._finish_task(self.bridge_log_task)
                await self._finish_task(self.bridge_watch_task)
                self.pipe_proc = None
                self.pipe_active = False
                self._active_bridge_args = None
                raise RuntimeError(f"Bridge exited immediately with code {proc.returncode}")

            self.host.logger.info(f"[HyperLED] Bridge started PID {proc.pid}")
            await self._emit_status_update()
            return "Pipe started"

        except Exception as e:
            self.host.logger.error(f"[HyperLED] Failed to start bridge: {e}")
            raise

    async def pause_pipe(self, apply_bg_effect: bool = True):
        """Frontend RPC alias for :meth:`stop_pipe` (pauses capture and activates background effect)."""
        return await self.stop_pipe(apply_bg_effect=apply_bg_effect)

    async def stop_pipe(self, apply_bg_effect: bool = True):
        """Frontend RPC: pause ``hyperled-bridge`` (or quit it if ``PAUSE`` fails)."""
        self._ensure_locks()
        async with self._pipe_lock:
            return await self._stop_pipe_locked(apply_bg_effect=apply_bg_effect)

    async def _stop_pipe_locked(self, apply_bg_effect: bool = True):
        """Pause the bridge via ``PAUSE`` IPC, keeping the process warm for fast resume.

        Caller must hold ``_pipe_lock``. When ``apply_bg_effect`` is True,
        activates the current profile's HyperHDR background effect now that
        capture frames are no longer overriding priority 240.
        """
        self.host.logger.debug("[HyperLED] stop_pipe called")
        await self._stop_video_tap(restore_bridge=False)

        if not self._bridge_process_alive():
            self.pipe_active = False
            self._active_bridge_args = None
            self.host.logger.debug("[HyperLED] Bridge not alive, nothing to stop")
            if apply_bg_effect:
                await self._apply_active_background_effect(already_locked=True)
            return "Pipe not running"

        self.host.logger.debug("[HyperLED] Sending pause command to bridge")
        if await self._run_bridge_ctl("PAUSE"):
            self.pipe_active = False
            self.host.logger.debug("[HyperLED] Bridge paused successfully")
            if apply_bg_effect:
                await self._apply_active_background_effect(already_locked=True)
            await self._emit_status_update()
            return "Pipe paused"

        self.host.logger.warning("[HyperLED] Pause command failed, falling back to quit")
        res = await self._quit_pipe_locked()
        if apply_bg_effect:
            await self._apply_active_background_effect(already_locked=True)
        return res

    async def quit_pipe(self):
        """Frontend RPC: fully terminate ``hyperled-bridge`` (used on unload/reconfigure)."""
        self._ensure_locks()
        async with self._pipe_lock:
            return await self._quit_pipe_locked()

    async def _quit_pipe_locked(self):
        """Send ``QUIT`` over the control socket, escalating to ``SIGTERM``/``SIGKILL`` if needed.

        Caller must hold ``_pipe_lock``. Sets ``_pipe_stopping = True`` so the
        exit watcher suppresses unexpected-exit warnings during teardown.
        """
        self.host.logger.debug("[HyperLED] quit_pipe called")
        await self._stop_video_tap(restore_bridge=False)

        if not self._bridge_process_alive():
            self.pipe_active = False
            self._active_bridge_args = None
            return "Pipe not running"

        proc = self.pipe_proc
        self._pipe_stopping = True
        try:
            await self._run_bridge_ctl("QUIT")

            if isinstance(proc, asyncio.subprocess.Process):
                if proc.returncode is None:
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=3.0)
                    except asyncio.TimeoutError:
                        self.host.logger.warning(
                            "[HyperLED] Bridge did not exit after -q, sending SIGTERM"
                        )
                        await self._terminate_proc(proc, "Bridge", timeout=3.0, kill_pg=True)
            else:
                try:
                    await asyncio.to_thread(proc.wait, 3)
                except psutil.TimeoutExpired:
                    self.host.logger.warning(
                        "[HyperLED] Bridge did not exit after -q, sending SIGTERM"
                    )
                    await self._terminate_proc(proc, "Bridge", timeout=3.0, kill_pg=True)

            self.pipe_proc = None
            self.pipe_active = False
            self._bridge_hdr_detected = False
            self._active_bridge_args = None

            await self._finish_task(self.bridge_log_task)
            await self._finish_task(self.bridge_watch_task)
            await self._finish_task(self.bridge_connectivity_task)
            self.bridge_log_task = None
            self.bridge_watch_task = None
            self.bridge_connectivity_task = None

            await self._emit_status_update()
            return "Pipe stopped"

        except Exception as e:
            self.host.logger.error(f"[HyperLED] Bridge stop error: {e}")
            raise
        finally:
            self._pipe_stopping = False

