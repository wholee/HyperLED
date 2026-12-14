"""Network discovery and pre-start HyperHDR SQLite database staging.

This module defines :class:`HyperhdrDatabaseMixin`, mixed into the main Decky
``Plugin`` class (see ``main.py``). It owns:

- Discovering reachable LAN IPv4 addresses and the configured LED controller
  type (via live ``config/getconfig`` RPC when running, falling back to
  ``hyperhdr.db`` when stopped) so the frontend can warn when HyperHDR is still
  configured with its default ``file`` controller.
- Pre-start seeding and offline profile staging of HyperHDR's SQLite database
  (``runtime_dir/hyperhdr/db/hyperhdr.db``) while HyperHDR is stopped.

While HyperHDR is running, all runtime configuration updates flow exclusively
over authenticated loopback JSON-RPC (``127.0.0.1:19444`` via
``HYPERLED_RPC_SECRET``) without direct SQLite writes or daemon restarts.
"""

import asyncio
import ipaddress
import json
import socket
import sqlite3
import time

from .proc_compat import psutil

from .constants import (
    DEFAULT_JSONSERVER_PORT,
    GLOBAL_HYPERHDR_SETTINGS_TYPES,
    LOCAL_HOST_ALIASES,
    VIRTUAL_IFACE_PREFIXES,
)


class HyperhdrDatabaseMixin:
    """Plugin mixin for LAN discovery, token storage, and HyperHDR SQLite DB patching."""

    # ---------------------------------------------------
    # Local JSON-RPC Token Store & HyperHDR SQLite DB
    # ---------------------------------------------------

    @staticmethod
    def _normalize_host_key(host: str | None) -> str:
        return str(host or "").strip().lower()

    @staticmethod
    def _strip_host_brackets(host: str) -> str:
        """Strip brackets from IPv6 host literals like ``[::1]``."""
        clean = str(host or "").strip()
        if clean.startswith("[") and clean.endswith("]"):
            return clean[1:-1].strip()
        return clean

    @classmethod
    def _is_local_host(cls, host: str | None) -> bool:
        """Return True if ``host`` refers to loopback (eligible for local SQLite DB access)."""
        return cls._normalize_host_key(cls._strip_host_brackets(host or "")) in LOCAL_HOST_ALIASES

    @staticmethod
    def _is_virtual_interface(ifname: str) -> bool:
        lower = str(ifname or "").strip().lower()
        return lower.startswith(VIRTUAL_IFACE_PREFIXES)

    @classmethod
    def _get_local_lan_ips(cls) -> list[str]:
        """Return candidate non-loopback IPv4 addresses for this machine, primary route first.

        Uses a non-transmitting UDP ``connect()`` against routable probe targets to
        ask the kernel routing table for the preferred outbound interface IP, then
        enumerates active interfaces via ``psutil`` and ranks physical NICs ahead
        of virtual/VPN/container interfaces (e.g. Docker, Tailscale, WireGuard).
        """
        primary_ip: str | None = None
        for probe_target in (("10.255.255.255", 1), ("192.0.2.1", 1), ("8.8.8.8", 80)):
            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(0.5)
                sock.connect(probe_target)
                candidate = sock.getsockname()[0]
                ip_obj = ipaddress.ip_address(candidate)
                if not ip_obj.is_loopback and not ip_obj.is_link_local and not ip_obj.is_unspecified:
                    primary_ip = candidate
                    break
            except (OSError, ValueError):
                continue
            finally:
                if sock is not None:
                    sock.close()

        physical_ips: list[str] = []
        virtual_ips: list[str] = []

        try:
            addrs = psutil.net_if_addrs()
            stats = psutil.net_if_stats()
        except Exception:
            addrs = {}
            stats = {}

        for ifname, ifaddrs in addrs.items():
            stat_entry = stats.get(ifname)
            if stat_entry is not None and not stat_entry.isup:
                continue
            is_virtual = cls._is_virtual_interface(ifname)
            for addr in ifaddrs:
                if addr.family != socket.AF_INET:
                    continue
                ip_str = str(addr.address or "").split("%", 1)[0].strip()
                if not ip_str:
                    continue
                try:
                    ip_obj = ipaddress.ip_address(ip_str)
                except ValueError:
                    continue
                if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified:
                    continue
                bucket = virtual_ips if is_virtual else physical_ips
                if ip_str not in bucket:
                    bucket.append(ip_str)

        ordered: list[str] = []
        if primary_ip and primary_ip not in virtual_ips:
            ordered.append(primary_ip)
        for ip_str in physical_ips:
            if ip_str not in ordered:
                ordered.append(ip_str)
        if not ordered:
            if primary_ip:
                ordered.append(primary_ip)
            for ip_str in virtual_ips:
                if ip_str not in ordered:
                    ordered.append(ip_str)

        return ordered

    @staticmethod
    def _parse_valid_port(raw_port: object, default: int) -> int:
        if isinstance(raw_port, bool) or raw_port is None:
            return default
        try:
            port_val = int(raw_port)
        except (TypeError, ValueError):
            return default
        return port_val if 1 <= port_val <= 65535 else default

    def _read_hyperhdr_controller_type(self) -> str:
        """Read the active HyperHDR LED controller type from live RPC or SQLite fallback."""
        if self._is_proc_alive(self.hyperhdr_proc) or not self._is_local_host(
            self.config.get("host", "127.0.0.1")
        ):
            sock = self._open_rpc_socket(timeout=1.0)
            if sock is not None:
                try:
                    resp = self._rpc_call(
                        sock,
                        {"command": "config", "subcommand": "getconfig", "tan": 21},
                        expected_command="config-getconfig",
                        expected_tan=21,
                    )
                    info = resp.get("info") if isinstance(resp, dict) else None
                    dev = info.get("device") if isinstance(info, dict) else None
                    raw_type = dev.get("type") if isinstance(dev, dict) else None
                    if isinstance(raw_type, str) and raw_type.strip():
                        return raw_type.strip().lower()
                except Exception:
                    pass
                finally:
                    sock.close()

        controller_type = ""
        if not self.hyperhdr_db_file.is_file():
            return controller_type
        try:
            with self._db_lock:
                conn = sqlite3.connect(str(self.hyperhdr_db_file), timeout=5.0)
                try:
                    raw_device = self._read_db_setting_locked(conn, "device", instance=0)
                finally:
                    conn.close()
            if isinstance(raw_device, dict):
                raw_type = raw_device.get("type")
                if isinstance(raw_type, str):
                    controller_type = raw_type.strip().lower()
        except Exception as e:
            self.host.logger.debug(
                f"[HyperLED] Failed reading device from HyperHDR DB: {e}"
            )
        return controller_type

    async def get_hyperhdr_webui_info(self) -> dict:
        """Return reachable LAN IP and active HyperHDR LED controller status."""

        def _resolve() -> dict:
            lan_ips = self._get_local_lan_ips()
            controller_type = self._read_hyperhdr_controller_type()
            primary_ip = lan_ips[0] if lan_ips else "127.0.0.1"
            return {
                "ip": primary_ip,
                "ips": lan_ips,
                "http_port": 0,
                "https_port": 0,
                "controller_type": controller_type,
                "is_debug_file_controller": controller_type == "file",
            }

        return await asyncio.to_thread(_resolve)

    @staticmethod
    def _utc_iso_now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())

    def _open_hyperhdr_db_locked(self) -> sqlite3.Connection:
        """Open ``hyperhdr.db`` with a 5s busy timeout and ensure ``auth``/``settings`` tables exist.

        Caller MUST hold ``self._db_lock``. Using ``timeout=5.0`` allows SQLite to
        wait out brief write locks held by a running HyperHDR daemon (WAL/journal
        busy retries), and creating the tables matches HyperHDR's own schema so
        first-run bootstrapping works even before HyperHDR has ever started.
        """
        self.hyperhdr_db_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.hyperhdr_db_file), timeout=5.0)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auth (
                user TEXT,
                password BLOB,
                token BLOB,
                salt BLOB,
                comment TEXT,
                portal_token TEXT,
                id TEXT,
                created_at TEXT,
                last_use TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                type TEXT,
                config TEXT,
                hyperhdr_instance INTEGER,
                updated_at TEXT
            )
            """
        )
        return conn

    @staticmethod
    def _read_db_setting_locked(
        conn: sqlite3.Connection,
        setting_type: str,
        instance: int = 0,
    ) -> dict | list | None:
        """Read and JSON-decode a row from HyperHDR's ``settings`` table.

        Global settings (``GLOBAL_HYPERHDR_SETTINGS_TYPES``, e.g. ``network``,
        ``jsonServer``, ``flatbufServer``, ``webConfig``) are stored with
        ``hyperhdr_instance IS NULL``, whereas per-instance settings (``color``,
        ``smoothing``, ``blackborderdetector``, effects, ``device``) are scoped by
        ``hyperhdr_instance``. Caller MUST hold ``self._db_lock``.
        """
        if setting_type in GLOBAL_HYPERHDR_SETTINGS_TYPES:
            row = conn.execute(
                "SELECT config FROM settings WHERE type = ? LIMIT 1",
                (setting_type,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT config FROM settings WHERE type = ? AND hyperhdr_instance = ? LIMIT 1",
                (setting_type, int(instance)),
            ).fetchone()
        if not row or row[0] is None:
            return None
        raw_cfg = row[0].decode("utf-8", errors="replace") if isinstance(row[0], bytes) else str(row[0])
        try:
            parsed = json.loads(raw_cfg)
            return parsed if isinstance(parsed, (dict, list)) else None
        except Exception:
            return None

    @classmethod
    def _write_db_setting_locked(
        cls,
        conn: sqlite3.Connection,
        setting_type: str,
        config_obj: dict | list,
        instance: int = 0,
    ) -> bool:
        """Upsert a JSON setting row into ``settings`` if its value actually changed.

        Returns True if a write was queued on ``conn`` (caller commits the
        transaction atomically via ``conn.commit()``) and False if the existing
        decoded JSON is already equal, avoiding unnecessary DB churn and restarts.
        """
        existing = cls._read_db_setting_locked(conn, setting_type, instance=instance)
        if existing is not None and existing == config_obj:
            return False

        serialized = json.dumps(config_obj, separators=(",", ":"))
        now_iso = cls._utc_iso_now()

        if setting_type in GLOBAL_HYPERHDR_SETTINGS_TYPES:
            exists_row = conn.execute(
                "SELECT 1 FROM settings WHERE type = ? LIMIT 1",
                (setting_type,),
            ).fetchone()
            if exists_row:
                conn.execute(
                    "UPDATE settings SET config = ?, updated_at = ? WHERE type = ?",
                    (serialized, now_iso, setting_type),
                )
            else:
                conn.execute(
                    "INSERT INTO settings (type, config, hyperhdr_instance, updated_at) VALUES (?, ?, NULL, ?)",
                    (setting_type, serialized, now_iso),
                )
        else:
            exists_row = conn.execute(
                "SELECT 1 FROM settings WHERE type = ? AND hyperhdr_instance = ? LIMIT 1",
                (setting_type, int(instance)),
            ).fetchone()
            if exists_row:
                conn.execute(
                    "UPDATE settings SET config = ?, updated_at = ? WHERE type = ? AND hyperhdr_instance = ?",
                    (serialized, now_iso, setting_type, int(instance)),
                )
            else:
                conn.execute(
                    "INSERT INTO settings (type, config, hyperhdr_instance, updated_at) VALUES (?, ?, ?, ?)",
                    (setting_type, serialized, int(instance), now_iso),
                )
        return True

    @staticmethod
    def _build_required_network_db_config(existing_net: dict | None = None) -> dict:
        """Build HyperHDR's ``network`` config row enforcing authenticated loopback API access.

        Headless HyperHDR binds ``JsonServer`` strictly to ``127.0.0.1`` and
        authenticates ``authorize/login`` via ``HYPERLED_RPC_SECRET``. Note:
        ``restirctedInternetAccessAPI`` intentionally matches HyperHDR's upstream
        spelling.
        """
        base = existing_net if isinstance(existing_net, dict) else {}
        raw_wl = base.get("ipWhitelist")
        whitelist = (
            [str(item) for item in raw_wl if isinstance(item, str)]
            if isinstance(raw_wl, list)
            else []
        )
        return {
            **base,
            "apiAuth": True,
            "internetAccessAPI": False,
            "restirctedInternetAccessAPI": False,
            "ipWhitelist": whitelist,
            "localApiAuth": True,
            "localAdminAuth": True,
        }

    def _build_flatbuf_db_config(
        self,
        existing_fbs: dict | None = None,
        hdr_override: bool | None = None,
    ) -> dict:
        base = existing_fbs if isinstance(existing_fbs, dict) else {}
        fbs_port = int(self.config.get("port", 19400))
        hdr_val = (
            bool(hdr_override)
            if hdr_override is not None
            else bool(base.get("hdrToneMapping", False))
        )
        return {
            **base,
            "enable": True,
            "port": fbs_port,
            "timeout": self._clamp_int(base.get("timeout"), 1, 3600, 5),
            "hdrToneMapping": hdr_val,
            "quarterOfFrameMode": bool(base.get("quarterOfFrameMode", False)),
        }

    def _bootstrap_hyperhdr_database(self) -> dict:
        """Seed baseline ``network``, ``jsonServer``, and ``flatbufServer`` rows in ``hyperhdr.db`` while stopped."""
        rpc_port = int(self.config.get("json_rpc_port", DEFAULT_JSONSERVER_PORT))
        settings_updated = False

        try:
            with self._db_lock:
                conn = self._open_hyperhdr_db_locked()
                try:
                    existing_net = self._read_db_setting_locked(conn, "network")
                    net_cfg = self._build_required_network_db_config(
                        existing_net if isinstance(existing_net, dict) else None
                    )
                    if self._write_db_setting_locked(conn, "network", net_cfg):
                        settings_updated = True

                    json_srv_cfg = {"port": rpc_port}
                    if self._write_db_setting_locked(conn, "jsonServer", json_srv_cfg):
                        settings_updated = True

                    existing_fbs = self._read_db_setting_locked(conn, "flatbufServer")
                    fbs_cfg = self._build_flatbuf_db_config(
                        existing_fbs if isinstance(existing_fbs, dict) else None
                    )
                    if self._write_db_setting_locked(conn, "flatbufServer", fbs_cfg):
                        settings_updated = True

                    conn.commit()
                finally:
                    conn.close()

            if settings_updated:
                self.host.logger.info(
                    "[HyperLED] Seeded required HyperHDR database settings (network/jsonServer/flatbufServer)"
                )
        except Exception as e:
            self.host.logger.error(f"[HyperLED] Failed bootstrapping HyperHDR SQLite database: {e}")

        return {"settings_updated": settings_updated}

    @staticmethod
    def _merge_section_preserving_unknown_keys(
        existing: dict | None,
        sanitized: dict,
    ) -> dict:
        """Merge sanitized HyperLED keys onto an existing DB JSON dict without losing unknown fields.

        Preserves HyperHDR-version-specific or Web-UI-only keys (including inside
        ``channelAdjustment[0]``) that HyperLED does not model or expose.
        """
        if not isinstance(existing, dict):
            return dict(sanitized)
        merged = {**existing, **sanitized}
        if (
            "channelAdjustment" in sanitized
            and isinstance(sanitized.get("channelAdjustment"), list)
            and sanitized["channelAdjustment"]
            and isinstance(existing.get("channelAdjustment"), list)
            and existing["channelAdjustment"]
            and isinstance(existing["channelAdjustment"][0], dict)
            and isinstance(sanitized["channelAdjustment"][0], dict)
        ):
            merged_ch0 = {
                **existing["channelAdjustment"][0],
                **sanitized["channelAdjustment"][0],
            }
            merged["channelAdjustment"] = [
                merged_ch0,
                *sanitized["channelAdjustment"][1:],
            ]
        return merged

    def _read_hyperhdr_sections_db(
        self,
    ) -> tuple[dict, dict, dict, dict, dict, bool] | None:
        """Read saved instance/global sections directly from HyperHDR's SQLite database if present."""
        if not self.hyperhdr_db_file.is_file():
            return None
        try:
            with self._db_lock:
                conn = sqlite3.connect(str(self.hyperhdr_db_file), timeout=5.0)
                try:
                    raw_color = self._read_db_setting_locked(conn, "color", instance=0)
                    raw_sm = self._read_db_setting_locked(conn, "smoothing", instance=0)
                    raw_bb = self._read_db_setting_locked(conn, "blackborderdetector", instance=0)
                    raw_fg = self._read_db_setting_locked(conn, "foregroundEffect", instance=0)
                    raw_bg = self._read_db_setting_locked(conn, "backgroundEffect", instance=0)
                    raw_fbs = self._read_db_setting_locked(conn, "flatbufServer")
                finally:
                    conn.close()
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] Failed reading sections from HyperHDR DB: {e}")
            return None

        if all(x is None for x in (raw_color, raw_sm, raw_bb, raw_fg, raw_bg, raw_fbs)):
            return None

        color_cfg, smoothing_cfg, bb_cfg, bg_cfg = self._merge_sections(
            {
                "color": raw_color if isinstance(raw_color, dict) else None,
                "smoothing": raw_sm if isinstance(raw_sm, dict) else None,
                "blackborderdetector": raw_bb if isinstance(raw_bb, dict) else None,
                "backgroundEffect": raw_bg if isinstance(raw_bg, dict) else None,
            }
        )
        fg_cfg = (
            self._sanitize_foreground_effect(raw_fg)
            if isinstance(raw_fg, dict)
            else self._default_sections()[3]
        )
        hdr_enabled = bool(
            isinstance(raw_fbs, dict) and raw_fbs.get("hdrToneMapping", False)
        )
        return color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg, hdr_enabled

    def _apply_sections_to_hyperhdr_db(
        self,
        color: dict | None = None,
        smoothing: dict | None = None,
        blackborderdetector: dict | None = None,
        background_effect: dict | None = None,
        foreground_effect: dict | None = None,
        hdr: bool | None = None,
        hdr_applied_live: bool = False,
        preserve_disabled_params: bool = False,
    ) -> dict:
        """Persist profile/effect sections and required RPC auth settings directly to HyperHDR SQLite DB.

        All reads and upserts execute inside a single SQLite transaction guarded
        by ``self._db_lock`` and committed atomically at the end. Computes
        ``restart_needed`` when any setting that HyperHDR only loads at startup
        (or via admin ``setconfig``) changed:
        - ``network`` changes
        - ``color.sparse_processing``
        - Active smoothing interpolator parameters (via ``_effective_smoothing_restart_keys``)
        - Active blackborder detector thresholds/frame counts
        - Enabling ``flatbufServer.hdrToneMapping`` when it was not applied live
          (HyperHDR initializes its HDR tone-mapping LUT on startup)

        When ``preserve_disabled_params`` is True and a section is disabled
        (``enable=False``), only flips ``enable`` in the DB so previously tuned
        parameters remain intact if the user re-enables the feature later.
        """
        clean_color = self._sanitize_color_config(color) if isinstance(color, dict) else None
        clean_sm = self._sanitize_smoothing_config(smoothing) if isinstance(smoothing, dict) else None
        clean_bb = (
            self._sanitize_blackborder_config(blackborderdetector)
            if isinstance(blackborderdetector, dict)
            else None
        )
        clean_bg = (
            self._sanitize_background_effect(background_effect)
            if isinstance(background_effect, dict)
            else None
        )
        clean_fg = (
            self._sanitize_foreground_effect(foreground_effect)
            if isinstance(foreground_effect, dict)
            else None
        )

        def_color, def_sm, def_bb, _, _ = self._default_sections()
        any_changed = False
        restart_needed = False
        try:
            with self._db_lock:
                conn = self._open_hyperhdr_db_locked()
                try:
                    existing_net = self._read_db_setting_locked(conn, "network")
                    net_cfg = self._build_required_network_db_config(
                        existing_net if isinstance(existing_net, dict) else None
                    )
                    if self._write_db_setting_locked(conn, "network", net_cfg):
                        any_changed = True
                        if isinstance(existing_net, dict) and existing_net != net_cfg:
                            restart_needed = True

                    if clean_color is not None:
                        existing_color = self._read_db_setting_locked(conn, "color", instance=0)
                        prev_sparse = bool(
                            (existing_color if isinstance(existing_color, dict) else def_color).get(
                                "sparse_processing", False
                            )
                        )
                        merged_color = self._merge_section_preserving_unknown_keys(
                            existing_color if isinstance(existing_color, dict) else None,
                            clean_color,
                        )
                        if self._write_db_setting_locked(conn, "color", merged_color, instance=0):
                            any_changed = True
                            if bool(clean_color.get("sparse_processing", False)) != prev_sparse:
                                restart_needed = True

                    if clean_sm is not None:
                        existing_sm = self._read_db_setting_locked(conn, "smoothing", instance=0)
                        prev_sm_clean = self._sanitize_smoothing_config(
                            existing_sm if isinstance(existing_sm, dict) else def_sm
                        )
                        if not clean_sm.get("enable", True) and preserve_disabled_params and isinstance(existing_sm, dict):
                            merged_sm = {**existing_sm, "enable": False}
                        else:
                            merged_sm = self._merge_section_preserving_unknown_keys(
                                existing_sm if isinstance(existing_sm, dict) else None,
                                clean_sm,
                            )
                        if self._write_db_setting_locked(conn, "smoothing", merged_sm, instance=0):
                            any_changed = True
                            if clean_sm.get("enable", True):
                                for sm_key in self._effective_smoothing_restart_keys(
                                    str(clean_sm.get("type") or "")
                                ):
                                    if clean_sm.get(sm_key) != prev_sm_clean.get(sm_key):
                                        restart_needed = True
                                        break

                    if clean_bb is not None:
                        existing_bb = self._read_db_setting_locked(
                            conn, "blackborderdetector", instance=0
                        )
                        prev_bb_clean = self._sanitize_blackborder_config(
                            existing_bb if isinstance(existing_bb, dict) else def_bb
                        )
                        if not clean_bb.get("enable", True) and preserve_disabled_params and isinstance(existing_bb, dict):
                            merged_bb = {**existing_bb, "enable": False}
                        else:
                            merged_bb = self._merge_section_preserving_unknown_keys(
                                existing_bb if isinstance(existing_bb, dict) else None,
                                clean_bb,
                            )
                        if self._write_db_setting_locked(
                            conn, "blackborderdetector", merged_bb, instance=0
                        ):
                            any_changed = True
                            if clean_bb.get("enable", True):
                                for bb_key in (
                                    "mode",
                                    "threshold",
                                    "unknownFrameCnt",
                                    "borderFrameCnt",
                                    "maxInconsistentCnt",
                                    "blurRemoveCnt",
                                ):
                                    if clean_bb.get(bb_key) != prev_bb_clean.get(bb_key):
                                        restart_needed = True
                                        break

                    if clean_bg is not None:
                        existing_bg = self._read_db_setting_locked(
                            conn, "backgroundEffect", instance=0
                        )
                        merged_bg = self._merge_section_preserving_unknown_keys(
                            existing_bg if isinstance(existing_bg, dict) else None,
                            clean_bg,
                        )
                        if self._write_db_setting_locked(
                            conn, "backgroundEffect", merged_bg, instance=0
                        ):
                            any_changed = True

                    if clean_fg is not None:
                        existing_fg = self._read_db_setting_locked(
                            conn, "foregroundEffect", instance=0
                        )
                        merged_fg = self._merge_section_preserving_unknown_keys(
                            existing_fg if isinstance(existing_fg, dict) else None,
                            clean_fg,
                        )
                        if self._write_db_setting_locked(
                            conn, "foregroundEffect", merged_fg, instance=0
                        ):
                            any_changed = True

                    if hdr is not None:
                        existing_fbs = self._read_db_setting_locked(conn, "flatbufServer")
                        prev_hdr = bool(
                            existing_fbs.get("hdrToneMapping", False)
                            if isinstance(existing_fbs, dict)
                            else False
                        )
                        fbs_cfg = self._build_flatbuf_db_config(
                            existing_fbs if isinstance(existing_fbs, dict) else None,
                            hdr_override=bool(hdr),
                        )
                        if self._write_db_setting_locked(conn, "flatbufServer", fbs_cfg):
                            any_changed = True
                            if bool(hdr) and not prev_hdr and not hdr_applied_live:
                                restart_needed = True

                    conn.commit()
                finally:
                    conn.close()
            if any_changed:
                self.host.logger.debug(
                    f"[HyperLED] Staged settings update to HyperHDR SQLite database"
                )
            return {"ok": True, "changed": any_changed, "restart_needed": restart_needed}
        except Exception as e:
            self.host.logger.error(f"[HyperLED] Failed updating HyperHDR SQLite database: {e}")
            return {"ok": False, "changed": False, "restart_needed": False}

