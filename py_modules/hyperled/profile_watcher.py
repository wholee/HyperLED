"""Desktop & cross-platform automatic profile switching watcher.

This module defines :class:`ProfileWatcherMixin`, composed into ``Plugin`` in
``main.py``. When Decky's Gaming Mode JS runtime is not active (e.g. SteamOS
Desktop Mode or standalone Linux desktops), it evaluates saved profile ``match``
rules against lightweight, zero-dependency OS signals:

1. **Steam Desktop AppIDs** (``/proc/<pid>/environ`` ``SteamAppId`` / ``SteamGameId``)
2. **Focused X11 Window** (optional ``xprop`` ``WM_CLASS`` when ``DISPLAY`` is present)
3. **Running Executables / Wine-Proton ``.exe``** (``/proc/<pid>/comm`` & ``cmdline``)
4. **Playing MPRIS2 Media Players** (``org.mpris.MediaPlayer2.*`` via session D-Bus)

It also exposes ``list_detected_apps()`` for the Local Web UI's "Pick from
Running Apps" helper.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


from .constants import APP_ID_SAFE_RE

_WATCHER_INTERVAL_S = 2.5

# Background system/session processes hidden from the WebUI "Pick from Running Apps"
# dropdown so users see actual applications, games, and media players.
_PICKER_NOISE_EXES = frozenset(
    {
        "systemd",
        "sd-pam",
        "dbus-daemon",
        "dbus-broker",
        "dbus-broker-launch",
        "pipewire",
        "pipewire-pulse",
        "wireplumber",
        "pulseaudio",
        "xdg-desktop-portal",
        "xdg-desktop-portal-kde",
        "xdg-desktop-portal-gtk",
        "xdg-desktop-portal-gnome",
        "xdg-document-portal",
        "xdg-permission-store",
        "at-spi-bus-launcher",
        "at-spi2-registryd",
        "gvfsd",
        "gvfsd-fuse",
        "kded5",
        "kded6",
        "kwin_wayland",
        "kwin_x11",
        "kwin_wayland_wrapper",
        "plasmashell",
        "ksmserver",
        "kglobalacceld",
        "kactivitymanagerd",
        "kwalletd5",
        "kwalletd6",
        "polkit-kde-authentication-agent-1",
        "org_kde_powerdevil",
        "xembedsniproxy",
        "gmenudbusmenuproxy",
        "kaccess",
        "startplasma-wayland",
        "startplasma-x11",
        "gnome-shell",
        "mutter",
        "gsd-media-keys",
        "xwayland",
        "xwaylandvideobridge",
        "bash",
        "sh",
        "zsh",
        "fish",
        "dash",
        "python",
        "python3",
        "node",
        "sh",
        "sleep",
        "cat",
        "grep",
        "awk",
        "sed",
        "ps",
        "top",
        "htop",
        "udevadm",
        "reaper",
        "steam",
        "steamwebhelper",
        "srt-bwrap",
        "pressure-vessel-wrap",
        "pressure-vessel-adverb",
        "wineserver",
        "services.exe",
        "winedevice.exe",
        "plugplay.exe",
        "svchost.exe",
        "rpcss.exe",
        "explorer.exe",
        "conhost.exe",
        "tabtip.exe",
        "start.exe",
        "hyperhdr",
        "hyperled-bridge",
        "hyperled-tray",
        "tray_helper.py",
        "main.py",
    }
)

_MPRIS_PREFIX = "org.mpris.MediaPlayer2."
_XPROP_WIN_RE = re.compile(r"0x[0-9a-fA-F]+")
_XPROP_QUOTED_RE = re.compile(r'"([^"]+)"')


class ProfileWatcherMixin:
    """Mixin adding desktop/cross-platform profile autodetection and app discovery."""

    def _init_profile_watcher_state(self) -> None:
        self._profile_watcher_task: asyncio.Task | None = None
        self._profile_match_cache: list[dict[str, Any]] | None = None
        self._profile_match_cache_mtime: float = -1.0

    def _invalidate_profile_match_cache(self) -> None:
        self._profile_match_cache = None
        self._profile_match_cache_mtime = -1.0

    def _load_profile_match_index(self) -> list[dict[str, Any]]:
        """Load and cache all non-default profiles that have effective match rules."""
        try:
            dir_mtime = self.games_dir.stat().st_mtime
        except OSError:
            return []

        if (
            self._profile_match_cache is not None
            and dir_mtime == self._profile_match_cache_mtime
        ):
            return self._profile_match_cache

        entries: list[dict[str, Any]] = []
        for path in sorted(self.games_dir.glob("*.json")):
            pid = path.stem
            if pid == "default" or not APP_ID_SAFE_RE.match(pid):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
            except Exception:
                continue
            eff = self._effective_profile_match(pid, data.get("match"))
            if not self._has_profile_match_rules(eff):
                continue
            entries.append(
                {
                    "app_id": pid,
                    "name": str(data.get("name") or pid).strip() or pid,
                    "steam_app_ids": set(eff["steam_app_ids"]),
                    "executables": set(eff["executables"]),
                    "wm_classes": set(eff["wm_classes"]),
                    "mpris_players": set(eff["mpris_players"]),
                }
            )

        self._profile_match_cache = entries
        self._profile_match_cache_mtime = dir_mtime
        return entries

    @staticmethod
    def _extract_exe_candidates_from_cmdline(raw_cmd: bytes) -> list[str]:
        """Extract lowercase executable basenames (including Wine/Proton .exe targets)."""
        if not raw_cmd:
            return []
        parts = [
            p.decode("utf-8", errors="ignore").strip()
            for p in raw_cmd.split(b"\x00")
            if p
        ]
        if not parts:
            return []

        out: list[str] = []
        seen: set[str] = set()

        def _add(name: str) -> None:
            low = name.strip().lower()
            if not low or len(low) > 128 or low in seen:
                return
            seen.add(low)
            out.append(low)

        arg0 = parts[0].replace("\\", "/")
        base0 = Path(arg0).name
        if base0:
            _add(base0)

        # Look for Windows .exe arguments passed through Wine/Proton/reaper wrappers.
        for tok in parts[1:8]:
            if ".exe" in tok.lower():
                clean_tok = tok.strip("\"'").replace("\\", "/")
                exe_name = Path(clean_tok).name
                if exe_name.lower().endswith(".exe"):
                    _add(exe_name)
                    stem = exe_name[:-4]
                    if stem:
                        _add(stem)
        return out

    def _scan_user_proc_context(self, uid: int, *, scan_steam_env: bool = True) -> dict[str, Any]:
        """Scan ``/proc`` once for user-owned executables and Steam Desktop AppIDs."""
        steam_games: dict[str, str] = {}
        executables: set[str] = set()
        picker_executables: set[str] = set()

        proc_root = Path("/proc")
        if not proc_root.is_dir():
            return {
                "steam_games": {},
                "executables": set(),
                "picker_executables": set(),
            }

        try:
            entries = list(proc_root.iterdir())
        except OSError:
            return {
                "steam_games": {},
                "executables": set(),
                "picker_executables": set(),
            }

        for entry in entries:
            pid_str = entry.name
            if not pid_str.isdigit():
                continue
            try:
                if os.stat(entry).st_uid != uid:
                    continue
            except OSError:
                continue

            comm = ""
            try:
                comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
            except OSError:
                pass

            raw_cmd = b""
            try:
                raw_cmd = (entry / "cmdline").read_bytes()
            except OSError:
                pass

            cmd_exes = self._extract_exe_candidates_from_cmdline(raw_cmd)
            if comm:
                executables.add(comm)
                if comm not in _PICKER_NOISE_EXES:
                    picker_executables.add(comm)
            for ex in cmd_exes:
                executables.add(ex)
                if ex not in _PICKER_NOISE_EXES:
                    picker_executables.add(ex)

            if scan_steam_env:
                try:
                    raw_env = (entry / "environ").read_bytes()
                except OSError:
                    raw_env = b""
                if raw_env and (b"SteamAppId=" in raw_env or b"SteamGameId=" in raw_env):
                    steam_id = ""
                    for item in raw_env.split(b"\x00"):
                        if item.startswith(b"SteamAppId=") or item.startswith(b"SteamGameId="):
                            val = item.split(b"=", 1)[1].decode("utf-8", errors="ignore").strip()
                            if val and val != "0" and APP_ID_SAFE_RE.match(val):
                                steam_id = val
                                if item.startswith(b"SteamAppId="):
                                    break
                    if steam_id:
                        best_label = next(
                            (e for e in cmd_exes if e.endswith(".exe") and e not in _PICKER_NOISE_EXES),
                            next((e for e in cmd_exes if e not in _PICKER_NOISE_EXES), comm),
                        )
                        if steam_id not in steam_games or (
                            best_label and not steam_games[steam_id]
                        ):
                            steam_games[steam_id] = best_label or ""

        return {
            "steam_games": steam_games,
            "executables": executables,
            "picker_executables": picker_executables,
        }

    def _query_mpris_players(self) -> list[dict[str, str]]:
        """Query active ``org.mpris.MediaPlayer2.*`` players on the desktop user's session bus."""
        busctl_bin = shutil.which("busctl")
        gdbus_bin = shutil.which("gdbus")
        if not busctl_bin and not gdbus_bin:
            return []

        popen_kwargs = self._get_desktop_session_popen_kwargs(capture_output=True)
        if not popen_kwargs:
            return []

        bus_names: list[str] = []
        try:
            if busctl_bin:
                res = subprocess.run(
                    [busctl_bin, "--user", "list", "--acquired", "--no-legend"],
                    timeout=1.5,
                    check=False,
                    **popen_kwargs,
                )
                if res.returncode == 0 and res.stdout:
                    for line in res.stdout.splitlines():
                        parts = line.split()
                        if parts and parts[0].startswith(_MPRIS_PREFIX):
                            bus_names.append(parts[0])
            elif gdbus_bin:
                res = subprocess.run(
                    [
                        gdbus_bin,
                        "call",
                        "--session",
                        "--dest",
                        "org.freedesktop.DBus",
                        "--object-path",
                        "/org/freedesktop/DBus",
                        "--method",
                        "org.freedesktop.DBus.ListNames",
                    ],
                    timeout=1.5,
                    check=False,
                    **popen_kwargs,
                )
                if res.returncode == 0 and res.stdout:
                    for match in re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", res.stdout):
                        bus_names.append(match)
        except Exception:
            return []

        players: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for bname in bus_names[:12]:
            short = bname[len(_MPRIS_PREFIX):].split(".", 1)[0].strip().lower()
            if not short:
                continue
            status = "Unknown"
            try:
                if busctl_bin:
                    res = subprocess.run(
                        [
                            busctl_bin,
                            "--user",
                            "get-property",
                            bname,
                            "/org/mpris/MediaPlayer2",
                            "org.mpris.MediaPlayer2.Player",
                            "PlaybackStatus",
                        ],
                        timeout=1.0,
                        check=False,
                        **popen_kwargs,
                    )
                    if res.returncode == 0 and res.stdout:
                        m = _XPROP_QUOTED_RE.search(res.stdout)
                        if m:
                            status = m.group(1)
                elif gdbus_bin:
                    res = subprocess.run(
                        [
                            gdbus_bin,
                            "call",
                            "--session",
                            "--dest",
                            bname,
                            "--object-path",
                            "/org/mpris/MediaPlayer2",
                            "--method",
                            "org.freedesktop.DBus.Properties.Get",
                            "org.mpris.MediaPlayer2.Player",
                            "PlaybackStatus",
                        ],
                        timeout=1.0,
                        check=False,
                        **popen_kwargs,
                    )
                    if res.returncode == 0 and res.stdout:
                        m = re.search(r"'([^']+)'", res.stdout)
                        if m:
                            status = m.group(1)
            except Exception:
                pass

            if short in seen_ids:
                # Prefer "Playing" if multiple instances of the same player exist.
                if status == "Playing":
                    for item in players:
                        if item["id"] == short:
                            item["status"] = "Playing"
                continue
            seen_ids.add(short)
            players.append({"id": short, "bus_name": bname, "status": status})

        return players

    def _query_active_x11_wm_classes(self) -> list[str]:
        """Best-effort active X11 window ``WM_CLASS`` lookup when ``DISPLAY`` and ``xprop`` exist."""
        xprop_bin = shutil.which("xprop")
        if not xprop_bin:
            return []
        popen_kwargs = self._get_desktop_session_popen_kwargs(capture_output=True)
        if not popen_kwargs:
            return []
        env = popen_kwargs.get("env") or {}
        if not str(env.get("DISPLAY") or "").strip():
            return []

        try:
            res = subprocess.run(
                [xprop_bin, "-root", "_NET_ACTIVE_WINDOW"],
                timeout=1.0,
                check=False,
                **popen_kwargs,
            )
            if res.returncode != 0 or not res.stdout:
                return []
            m = _XPROP_WIN_RE.search(res.stdout)
            if not m or m.group(0) in ("0x0", "0x00"):
                return []
            win_id = m.group(0)

            res2 = subprocess.run(
                [xprop_bin, "-id", win_id, "WM_CLASS"],
                timeout=1.0,
                check=False,
                **popen_kwargs,
            )
            if res2.returncode != 0 or not res2.stdout:
                return []
            classes = [c.strip().lower() for c in _XPROP_QUOTED_RE.findall(res2.stdout) if c.strip()]
            return list(dict.fromkeys(classes))
        except Exception:
            return []

    @staticmethod
    def _match_profile_from_context(
        index: list[dict[str, Any]],
        steam_games: dict[str, str],
        executables: set[str],
        wm_classes: list[str],
        mpris_players: list[dict[str, str]],
    ) -> tuple[str | None, str]:
        """Resolve highest-priority matching profile ID and human-readable reason.

        Priority order:
        1. Steam AppID (``steam_app_ids``)
        2. Focused X11 window ``WM_CLASS`` (``wm_classes``)
        3. Running executable / Wine-Proton ``.exe`` (``executables``)
        4. Playing MPRIS2 media player (``mpris_players``)
        """
        if steam_games:
            for item in index:
                for sid in steam_games:
                    if sid in item["steam_app_ids"]:
                        label = steam_games[sid]
                        reason = f"Steam: {label} ({sid})" if label else f"Steam App {sid}"
                        return item["app_id"], reason

        if wm_classes:
            wm_set = set(wm_classes)
            for item in index:
                matched = item["wm_classes"].intersection(wm_set)
                if matched:
                    return item["app_id"], f"Window: {sorted(matched)[0]}"

        if executables:
            for item in index:
                matched = item["executables"].intersection(executables)
                if matched:
                    return item["app_id"], f"App: {sorted(matched)[0]}"

        playing_ids = {
            p["id"]
            for p in mpris_players
            if str(p.get("status") or "").lower() == "playing"
        }
        if playing_ids:
            for item in index:
                matched = item["mpris_players"].intersection(playing_ids)
                if matched:
                    return item["app_id"], f"Media: {sorted(matched)[0]}"

        return None, ""

    def _probe_desktop_context_sync(
        self,
        *,
        need_steam: bool = True,
        need_wm_class: bool = False,
        need_mpris: bool = False,
    ) -> dict[str, Any]:
        uid, _, _, _ = self._resolve_user_identity()
        proc_ctx = self._scan_user_proc_context(uid, scan_steam_env=need_steam)
        wm_classes = self._query_active_x11_wm_classes() if need_wm_class else []
        mpris_players = self._query_mpris_players() if need_mpris else []
        return {
            "steam_games": proc_ctx["steam_games"],
            "executables": proc_ctx["executables"],
            "picker_executables": proc_ctx["picker_executables"],
            "wm_classes": wm_classes,
            "mpris_players": mpris_players,
        }

    async def list_detected_apps(self) -> dict[str, Any]:
        """Frontend RPC: return currently running Steam games, apps, media players, and active window."""
        ctx = await asyncio.to_thread(
            self._probe_desktop_context_sync,
            need_steam=True,
            need_wm_class=True,
            need_mpris=True,
        )
        steam_list = [
            {
                "app_id": sid,
                "label": f"{label} ({sid})" if label else f"Steam App {sid}",
            }
            for sid, label in sorted(ctx["steam_games"].items())
        ]
        mpris_list = [
            {"id": p["id"], "status": p["status"]}
            for p in sorted(ctx["mpris_players"], key=lambda x: (x["status"] != "Playing", x["id"]))
        ]
        exe_list = sorted(ctx["picker_executables"])[:60]
        return {
            "steam_games": steam_list,
            "mpris_players": mpris_list,
            "wm_classes": ctx["wm_classes"],
            "executables": exe_list,
        }

    async def _evaluate_desktop_profile_once(self, *, apply_now: bool = True) -> str:
        """Run one desktop autodetection pass and apply profile changes if in Auto mode."""
        if not self.config.get("auto_profile_switching", True):
            return "default"
        if getattr(self, "_decky_game_active", False):
            return self._resolve_active_profile_id()

        index = await asyncio.to_thread(self._load_profile_match_index)
        if not index:
            self._auto_matched_profile = ""
            self._auto_match_reason = ""
            return "default"

        need_steam = any(bool(i["steam_app_ids"]) for i in index)
        need_wm = any(bool(i["wm_classes"]) for i in index)
        need_mpris = any(bool(i["mpris_players"]) for i in index)

        ctx = await asyncio.to_thread(
            self._probe_desktop_context_sync,
            need_steam=need_steam,
            need_wm_class=need_wm,
            need_mpris=need_mpris,
        )
        matched_id, reason = self._match_profile_from_context(
            index,
            ctx["steam_games"],
            ctx["executables"],
            ctx["wm_classes"],
            ctx["mpris_players"],
        )

        target_id = matched_id or "default"
        prev_matched = str(getattr(self, "_auto_matched_profile", "") or "")
        prev_reason = str(getattr(self, "_auto_match_reason", "") or "")
        self._auto_matched_profile = matched_id or ""
        self._auto_match_reason = reason

        if not apply_now:
            return target_id

        if getattr(self, "_manual_pinned_profile", ""):
            if prev_matched != self._auto_matched_profile or prev_reason != self._auto_match_reason:
                await self._emit_status_update()
            return self._manual_pinned_profile

        current_applied = str(self._active_applied_profile or "default")
        if target_id != current_applied:
            self.host.logger.info(
                f"[HyperLED] Auto-switching profile: {current_applied} -> {target_id}"
                + (f" ({reason})" if reason else " (no matching app)")
            )
            async with self._game_state_lock:
                # Re-check inside lock in case Decky Gaming Mode or a manual pin intervened.
                if getattr(self, "_decky_game_active", False) or getattr(self, "_manual_pinned_profile", ""):
                    return self._resolve_active_profile_id()
                await self.apply_game_profile(target_id, manual_override=False)
        elif prev_reason != self._auto_match_reason:
            await self._emit_status_update()

        return target_id

    async def _profile_watcher_loop(self) -> None:
        """Background loop evaluating desktop profile match rules every few seconds."""
        self.host.logger.debug("[HyperLED] Desktop profile autodetection watcher started")
        try:
            while not self._shutting_down:
                try:
                    if self.config.get("auto_profile_switching", True):
                        await self._evaluate_desktop_profile_once(apply_now=True)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.host.logger.debug(f"[HyperLED] Profile watcher tick error: {e}")
                await asyncio.sleep(_WATCHER_INTERVAL_S)
        except asyncio.CancelledError:
            pass
        finally:
            self.host.logger.debug("[HyperLED] Desktop profile autodetection watcher stopped")

    async def _sync_profile_watcher_state(self) -> None:
        """Start or stop the background profile watcher according to ``auto_profile_switching``."""
        want = bool(self.config.get("auto_profile_switching", True)) and not self._shutting_down
        task = getattr(self, "_profile_watcher_task", None)
        if want:
            if task is None or task.done():
                self._profile_watcher_task = asyncio.create_task(self._profile_watcher_loop())
        else:
            if task is not None and not task.done():
                task.cancel()
                try:
                    await asyncio.wait_for(task, timeout=1.5)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass
            self._profile_watcher_task = None
            if not getattr(self, "_decky_game_active", False):
                self._auto_matched_profile = ""
                self._auto_match_reason = ""
            await self._emit_status_update()
