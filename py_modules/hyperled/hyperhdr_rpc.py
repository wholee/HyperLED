"""HyperHDR JSON-RPC client and live visual-state mixin for HyperLED.

``HyperhdrRpcMixin`` is composed into ``Plugin`` in ``main.py`` and implements
blocking TCP communication with HyperHDR's JSONServer (default port 19444;
called from async entry points via ``asyncio.to_thread``).

Key responsibilities:
- **Wire framing**: Newline-delimited JSON request/response framing with
  ``command`` and ``tan`` (Transaction Number) matching to filter out
  unsolicited HyperHDR push events on the same TCP stream.
- **Authentication & local token self-healing**: Logs in with per-host tokens
  from ``tokens.json``; for local daemons, re-bootstraps the loopback token in
  HyperHDR's SQLite DB and retries once if rejected.
- **State introspection**: Combines ``config/getconfig`` (DB-backed config)
  with ``serverinfo`` (live component toggles, HDR mode, priority channels, and
  active color adjustments) to populate ``_live_applied_state`` and
  ``_memory_db_state`` for diffing.
- **Diff-driven live dispatch**: Sends only the minimal set of RPC commands
  needed for changed visual sections (LEDDEVICE, color adjustment, mapping
  type, smoothing, blackborder, HDR LUT/component, foreground/background
  effects) and coordinates pausing/resuming ``hyperled-bridge`` when a
  priority-240 background effect is toggled.
"""

import asyncio
import json
import socket

import decky

from .constants import (
    ALLOWED_TEMP_SETTINGS,
    DEFAULT_JSONSERVER_PORT,
    MAX_RPC_BUFFER_BYTES,
)


class HyperhdrRpcMixin:
    """Mixin encapsulating HyperHDR JSONServer TCP RPC and background-effect sync."""

    @staticmethod
    def _rpc_call(
        sock: socket.socket,
        payload: dict,
        expected_command: str | None = None,
        expected_tan: int | None = None,
    ) -> dict:
        """Send one newline-delimited JSON-RPC request and return its matching reply.

        HyperHDR's JSONServer may interleave asynchronous notifications (e.g.
        ``priorities-update``) on the same TCP connection, so incoming lines are
        consumed until one matches ``expected_command`` and/or ``tan``. Buffers
        are capped at ``MAX_RPC_BUFFER_BYTES`` to guard against unbounded reads.
        """
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buf = bytearray()
        target_tan = expected_tan if expected_tan is not None else payload.get("tan")

        while True:
            while b"\n" in buf:
                raw_line, rest = buf.split(b"\n", 1)
                buf = bytearray(rest)
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                # Skip unsolicited server push events that don't match our command/tan.
                if expected_command and parsed.get("command") != expected_command:
                    if target_tan is None or parsed.get("tan") != target_tan:
                        continue
                elif target_tan is not None and parsed.get("tan") is not None:
                    if parsed.get("tan") != target_tan:
                        continue
                return parsed

            chunk = sock.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > MAX_RPC_BUFFER_BYTES:
                raise RuntimeError("HyperHDR JSON-RPC response exceeded maximum buffer size")

        line = buf.decode("utf-8", errors="replace").strip()
        if line:
            parsed = json.loads(line)
            return parsed if isinstance(parsed, dict) else {}
        return {}

    def _open_rpc_socket(
        self,
        token: str | None = None,
        host: str | None = None,
        port: int | None = None,
        timeout: float = 1.5,
    ) -> socket.socket | None:
        """Open a TCP connection to HyperHDR JSONServer and authenticate if a token is configured.

        For local hosts (when no explicit ``token`` override is provided),
        performs up to two attempts: if the loopback token is missing or
        rejected by HyperHDR, re-syncs the token into HyperHDR's SQLite DB via
        ``_bootstrap_hyperhdr_database()`` and retries once.
        """
        raw_host = str(
            host if host is not None else self.config.get("host", "127.0.0.1")
        ).strip()
        target_host = self._strip_host_brackets(raw_host)
        if not target_host:
            return None

        rpc_port = int(
            port if port is not None else self.config.get("json_rpc_port", DEFAULT_JSONSERVER_PORT)
        )
        is_local = self._is_local_host(target_host)

        max_attempts = 2 if (is_local and token is None) else 1
        for attempt in range(max_attempts):
            effective_token = (
                token
                if token is not None
                else self._get_token_for_host(target_host)
            )
            if not effective_token and is_local and attempt == 0:
                self._bootstrap_hyperhdr_database()
                effective_token = self._get_token_for_host(target_host)

            sock = None
            try:
                sock = socket.create_connection((target_host, rpc_port), timeout=timeout)
                sock.settimeout(timeout)
                if effective_token:
                    resp = self._rpc_call(
                        sock,
                        {
                            "command": "authorize",
                            "subcommand": "login",
                            "token": effective_token,
                            "tan": 1,
                        },
                        expected_command="authorize-login",
                        expected_tan=1,
                    )
                    if not resp.get("success", False):
                        sock.close()
                        sock = None
                        if attempt + 1 < max_attempts:
                            decky.logger.info(
                                "[HyperLED] Local JSON-RPC token rejected; re-syncing token in HyperHDR database"
                            )
                            self._bootstrap_hyperhdr_database()
                            continue
                        # If a stored token was revoked or belongs to a wiped DB while
                        # HyperHDR does not require token auth on this connection (e.g.
                        # localApiAuth=false or apiAuth=false), fall back to an
                        # unauthenticated socket rather than locking out RPC.
                        unauth_sock = None
                        try:
                            unauth_sock = socket.create_connection((target_host, rpc_port), timeout=timeout)
                            unauth_sock.settimeout(timeout)
                            req_resp = self._rpc_call(
                                unauth_sock,
                                {
                                    "command": "authorize",
                                    "subcommand": "tokenRequired",
                                    "tan": 1,
                                },
                                expected_command="authorize-tokenRequired",
                                expected_tan=1,
                            )
                            req_info = req_resp.get("info") if isinstance(req_resp, dict) else None
                            if (
                                req_resp.get("success", False)
                                and isinstance(req_info, dict)
                                and not bool(req_info.get("required", True))
                            ):
                                decky.logger.info(
                                    f"[HyperLED] Stored token rejected on {target_host}:{rpc_port}, "
                                    "but token auth is not required; proceeding unauthenticated"
                                )
                                return unauth_sock
                        except Exception:
                            pass
                        if unauth_sock is not None:
                            unauth_sock.close()
                        decky.logger.warning(
                            f"[HyperLED] HyperHDR JSONServer login failed on {target_host}:{rpc_port}: {resp}"
                        )
                        return None
                return sock
            except Exception:
                if sock is not None:
                    sock.close()
                return None
        return None

    async def _can_use_hyperhdr_rpc(self) -> bool:
        """True if local HyperHDR daemon is running or a remote HyperHDR host is configured."""
        if await self.status_running():
            return True
        return not self._is_local_host(self.config.get("host", ""))


    def _read_active_hyperhdr_sections_rpc(
        self,
    ) -> tuple[dict, dict, dict, dict, dict, bool] | None:
        """Query live sections from HyperHDR JSONServer via config-getconfig (if authorized), serverinfo, or SQLite DB."""
        sock = self._open_rpc_socket()
        if sock is None:
            return self._read_hyperhdr_sections_db()

        db_fallback = self._read_hyperhdr_sections_db()
        if db_fallback is not None:
            color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg, hdr_enabled = db_fallback
        else:
            color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg = self._default_sections()
            hdr_enabled = False

        try:
            get_resp = self._rpc_call(
                sock,
                {"command": "config", "subcommand": "getconfig", "tan": 11},
                expected_command="config-getconfig",
                expected_tan=11,
            )
            if get_resp.get("success", False) and isinstance(get_resp.get("info"), dict):
                full_cfg = get_resp["info"]
                color_cfg, smoothing_cfg, bb_cfg, bg_cfg = self._merge_sections(full_cfg)
                if isinstance(full_cfg.get("foregroundEffect"), dict):
                    fg_cfg = self._sanitize_foreground_effect(full_cfg["foregroundEffect"])
                if isinstance(full_cfg.get("flatbufServer"), dict):
                    hdr_enabled = bool(
                        full_cfg["flatbufServer"].get("hdrToneMapping", hdr_enabled)
                    )
                return color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg, hdr_enabled

            resp = self._rpc_call(
                sock,
                {"command": "serverinfo", "tan": 1},
                expected_command="serverinfo",
                expected_tan=1,
            )
            if not resp.get("success", False):
                return db_fallback

            info = resp.get("info")
            if not isinstance(info, dict):
                return color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg, hdr_enabled

            if "videomodehdr" in info and isinstance(info.get("videomodehdr"), (int, float)):
                hdr_enabled = int(info["videomodehdr"]) != 0

            if isinstance(info.get("imageToLedMappingType"), str):
                color_cfg["imageToLedMappingType"] = self._normalize_mapping_type(
                    info["imageToLedMappingType"]
                )

            adjustments = info.get("adjustment")
            if isinstance(adjustments, list) and adjustments and isinstance(adjustments[0], dict):
                ch0 = adjustments[0]
                mapped = {
                    k: v
                    for k, v in ch0.items()
                    if k
                    in (
                        "classic_config",
                        "temperatureSetting",
                        "temperatureRed",
                        "temperatureGreen",
                        "temperatureBlue",
                        "red",
                        "green",
                        "blue",
                        "cyan",
                        "magenta",
                        "yellow",
                        "white",
                        "black",
                        "scaleOutput",
                        "gamma",
                        "luminanceGain",
                        "saturationGain",
                        "backlightThreshold",
                        "backlightColored",
                        "powerLimit",
                    )
                }
                if mapped:
                    color_cfg = self._sanitize_color_config(
                        {**color_cfg, "channelAdjustment": [{**color_cfg["channelAdjustment"][0], **mapped}]}
                    )

            return color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg, hdr_enabled
        except Exception as e:
            decky.logger.debug(f"[HyperLED] RPC serverinfo read failed: {e}")
            return db_fallback
        finally:
            sock.close()

    def _read_active_hyperhdr_state_rpc(self) -> tuple[dict, dict] | None:
        """Read both live runtime state and in-memory DB-backed sections from a running HyperHDR instance.

        Queries ``config/getconfig`` first (if authorized) to capture the
        daemon's full in-memory config baseline (``mem_state``), then overlays
        live runtime state from ``serverinfo`` (component switches, HDR mode,
        priority-240 HyperLED background effect, mapping type, and channel-0
        color adjustments) into ``live_state``. Separating ``live_state`` from
        ``mem_state`` lets profile diffing tell whether a change can be applied
        purely via live RPC or requires persisting to SQLite / restarting.
        """
        sock = self._open_rpc_socket()
        if sock is None:
            return None

        db_fallback = self._read_hyperhdr_sections_db()
        if db_fallback is not None:
            color_cfg, smoothing_cfg, bb_cfg, _, bg_cfg, db_hdr = db_fallback
        else:
            color_cfg, smoothing_cfg, bb_cfg, _, bg_cfg = self._default_sections()
            db_hdr = False

        mem_hdr = bool(db_hdr)
        hdr_enabled = bool(db_hdr)
        mem_color = json.loads(json.dumps(color_cfg))
        mem_sm = json.loads(json.dumps(smoothing_cfg))
        mem_bb = json.loads(json.dumps(bb_cfg))
        live_color = json.loads(json.dumps(color_cfg))
        live_sm = json.loads(json.dumps(smoothing_cfg))
        live_bb = json.loads(json.dumps(bb_cfg))
        live_bg = json.loads(json.dumps(bg_cfg))
        led_enabled = True
        bg_priority_active = False

        try:
            get_resp = self._rpc_call(
                sock,
                {"command": "config", "subcommand": "getconfig", "tan": 11},
                expected_command="config-getconfig",
                expected_tan=11,
            )
            if get_resp.get("success", False) and isinstance(get_resp.get("info"), dict):
                full_cfg = get_resp["info"]
                c_cfg, s_cfg, b_cfg, bg_c = self._merge_sections(full_cfg)
                mem_color = json.loads(json.dumps(c_cfg))
                mem_sm = json.loads(json.dumps(s_cfg))
                mem_bb = json.loads(json.dumps(b_cfg))
                live_color = json.loads(json.dumps(c_cfg))
                live_sm = json.loads(json.dumps(s_cfg))
                live_bb = json.loads(json.dumps(b_cfg))
                live_bg = json.loads(json.dumps(bg_c))
                if isinstance(full_cfg.get("flatbufServer"), dict):
                    mem_hdr = bool(
                        full_cfg["flatbufServer"].get("hdrToneMapping", mem_hdr)
                    )
                    hdr_enabled = mem_hdr
            elif get_resp.get("error") == "No Authorization":
                # Cache unauthorized status so subsequent edits skip getconfig/setconfig.
                self._setconfig_unauth_logged = True

            resp = self._rpc_call(
                sock,
                {"command": "serverinfo", "tan": 1},
                expected_command="serverinfo",
                expected_tan=1,
            )
            if resp.get("success", False) and isinstance(resp.get("info"), dict):
                info = resp["info"]
                if "videomodehdr" in info and isinstance(info.get("videomodehdr"), (int, float)):
                    hdr_enabled = int(info["videomodehdr"]) != 0

                components = info.get("components")
                if isinstance(components, list):
                    for comp in components:
                        if not isinstance(comp, dict):
                            continue
                        comp_name = str(comp.get("name") or "").strip().upper()
                        comp_enabled = bool(comp.get("enabled", True))
                        if comp_name == "LEDDEVICE":
                            led_enabled = comp_enabled
                        elif comp_name == "SMOOTHING":
                            live_sm["enable"] = comp_enabled
                        elif comp_name == "BLACKBORDER":
                            live_bb["enable"] = comp_enabled
                        elif comp_name == "HDR":
                            hdr_enabled = hdr_enabled and comp_enabled

                priorities = info.get("priorities")
                if isinstance(priorities, list):
                    for prio in priorities:
                        if (
                            isinstance(prio, dict)
                            and prio.get("priority") == 240
                            and str(prio.get("origin") or "").startswith("HyperLED")
                        ):
                            bg_priority_active = True
                            break

                if isinstance(info.get("imageToLedMappingType"), str):
                    live_color["imageToLedMappingType"] = self._normalize_mapping_type(
                        info["imageToLedMappingType"]
                    )

                adjustments = info.get("adjustment")
                if isinstance(adjustments, list) and adjustments and isinstance(adjustments[0], dict):
                    ch0 = adjustments[0]
                    mapped = {
                        k: v
                        for k, v in ch0.items()
                        if k
                        in (
                            "classic_config",
                            "temperatureSetting",
                            "temperatureRed",
                            "temperatureGreen",
                            "temperatureBlue",
                            "red",
                            "green",
                            "blue",
                            "cyan",
                            "magenta",
                            "yellow",
                            "white",
                            "black",
                            "scaleOutput",
                            "gamma",
                            "luminanceGain",
                            "saturationGain",
                            "backlightThreshold",
                            "backlightColored",
                            "powerLimit",
                        )
                    }
                    if mapped:
                        live_color = self._sanitize_color_config(
                            {
                                **live_color,
                                "channelAdjustment": [
                                    {**live_color["channelAdjustment"][0], **mapped}
                                ],
                            }
                        )

            live_state = {
                "enabled": bool(led_enabled),
                "hdr": bool(hdr_enabled),
                "color": live_color,
                "smoothing": live_sm,
                "blackborderdetector": live_bb,
                "backgroundEffect": live_bg,
                "bg_priority_active": bool(bg_priority_active),
            }
            mem_state = {
                "boot_hdr_tone_mapping": bool(mem_hdr),
                "db_hdr_tone_mapping": bool(db_hdr),
                "sparse_processing": bool(mem_color.get("sparse_processing", False)),
                "smoothing": mem_sm,
                "blackborderdetector": mem_bb,
            }
            return live_state, mem_state
        except Exception as e:
            decky.logger.debug(f"[HyperLED] RPC active state read failed: {e}")
            return None
        finally:
            sock.close()


    def _send_foreground_effect_rpc(
        self,
        sock,
        clean_fg: dict,
        clean_prev_fg: dict | None,
    ) -> bool:
        """Activate or clear foreground (startup) effect over an open JSON-RPC socket.

        Uses priority ``50`` (``origin="HyperLED-Startup"``) so startup effects
        preempt both video capture (typically priority 100-150) and background
        effects (priority 240) for ``duration_ms``.
        """
        fg_priority = 50
        fg_changed = clean_fg != clean_prev_fg
        prev_enabled = bool(clean_prev_fg["enable"]) if clean_prev_fg is not None else False
        if clean_fg["enable"] and fg_changed:
            if clean_fg["type"] == "color":
                fg_cmd: dict = {
                    "command": "color",
                    "color": clean_fg["color"],
                    "priority": fg_priority,
                    "origin": "HyperLED-Startup",
                    "tan": 8,
                }
            else:
                fg_cmd = {
                    "command": "effect",
                    "effect": {"name": clean_fg["effect"]},
                    "priority": fg_priority,
                    "origin": "HyperLED-Startup",
                    "tan": 8,
                }
            if clean_fg["duration_ms"] > 0:
                fg_cmd["duration"] = clean_fg["duration_ms"]
            fg_resp = self._rpc_call(sock, fg_cmd, expected_tan=8)
            if fg_resp.get("success", False):
                self._last_applied_fg = dict(clean_fg)
                return True
            decky.logger.warning(f"[HyperLED] foregroundEffect activate failed: {fg_resp}")
            return False
        elif not clean_fg["enable"] and (prev_enabled or fg_changed):
            clr_fg_resp = self._rpc_call(
                sock,
                {
                    "command": "clear",
                    "priority": fg_priority,
                    "tan": 9,
                },
                expected_command="clear",
                expected_tan=9,
            )
            if clr_fg_resp.get("success", False):
                self._last_applied_fg = dict(clean_fg)
                return True
        return False

    def _apply_foreground_effect_rpc(
        self,
        clean_fg: dict,
        prev_foreground_effect: dict | None = None,
    ) -> dict:
        """Open a JSON-RPC connection, persist foregroundEffect if permitted, and preview/clear it live."""
        target_host = str(self.config.get("host", "127.0.0.1")).strip()
        rpc_port = int(self.config.get("json_rpc_port", DEFAULT_JSONSERVER_PORT))
        clean_prev_fg = (
            self._sanitize_foreground_effect(prev_foreground_effect)
            if isinstance(prev_foreground_effect, dict)
            else None
        )
        fg_changed = clean_prev_fg is None or clean_fg != clean_prev_fg
        sock = self._open_rpc_socket(host=target_host, port=rpc_port)
        if sock is None:
            decky.logger.warning(
                f"[HyperLED] HyperHDR JSONServer RPC connection failed on {target_host}:{rpc_port}"
            )
            return {
                "rpc_ok": False,
                "needs_setconfig": fg_changed,
                "setconfig_applied": False,
            }

        any_ok = False
        setconfig_applied = False
        try:
            if fg_changed:
                get_resp = self._rpc_call(
                    sock,
                    {"command": "config", "subcommand": "getconfig", "tan": 12},
                    expected_command="config-getconfig",
                    expected_tan=12,
                )
                if get_resp.get("success", False) and isinstance(get_resp.get("info"), dict):
                    merged_full_cfg = dict(get_resp["info"])
                    merged_full_cfg["foregroundEffect"] = self._merge_section_preserving_unknown_keys(
                        merged_full_cfg.get("foregroundEffect")
                        if isinstance(merged_full_cfg.get("foregroundEffect"), dict)
                        else None,
                        clean_fg,
                    )
                    set_resp = self._rpc_call(
                        sock,
                        {
                            "command": "config",
                            "subcommand": "setconfig",
                            "tan": 4,
                            "config": merged_full_cfg,
                        },
                        expected_command="config-setconfig",
                        expected_tan=4,
                    )
                    if set_resp.get("success", False):
                        any_ok = True
                        setconfig_applied = True

            if self._send_foreground_effect_rpc(sock, clean_fg, clean_prev_fg):
                any_ok = True
            return {
                "rpc_ok": any_ok,
                "needs_setconfig": fg_changed,
                "setconfig_applied": setconfig_applied,
            }
        except Exception as e:
            decky.logger.warning(
                f"[HyperLED] HyperHDR foregroundEffect RPC failed on {target_host}:{rpc_port}: {e}"
            )
            return {
                "rpc_ok": any_ok,
                "needs_setconfig": fg_changed,
                "setconfig_applied": setconfig_applied,
            }
        finally:
            sock.close()

    def _send_hyperhdr_json_rpc(
        self,
        color: dict | None,
        blackborderdetector: dict | None,
        foreground_effect: dict | None = None,
        prev_color: dict | None = None,
        prev_blackborder: dict | None = None,
        led_enabled: bool = True,
        smoothing: dict | None = None,
        prev_smoothing: dict | None = None,
        background_effect: dict | None = None,
        prev_background_effect: dict | None = None,
        prev_foreground_effect: dict | None = None,
        hdr: bool | None = None,
        prev_hdr: bool | None = None,
        diff: dict | None = None,
    ) -> dict:
        """Apply only changed color, smoothing, blackborderdetector, HDR, foreground/background effects, and LEDDEVICE state live.

        When ``diff`` (computed by ``ProfilesMixin._compute_profile_diff``) is
        supplied, only the RPC commands for changed subsections are dispatched;
        otherwise all non-None sections are pushed. If admin auth allows
        ``config/getconfig`` + ``config/setconfig``, full section updates are
        merged while preserving unknown HyperHDR keys; otherwise live-only
        commands (including the ``smoothing/single`` time fallback) are used.

        Returns a status dict with keys ``rpc_ok``, ``needs_setconfig``,
        ``setconfig_applied``, ``hdr_live_ok``, and optionally ``skipped``.
        """
        target_host = str(self.config.get("host", "127.0.0.1")).strip()
        rpc_port = int(self.config.get("json_rpc_port", DEFAULT_JSONSERVER_PORT))

        bg_explicit = isinstance(background_effect, dict)
        clean_bg = (
            self._sanitize_background_effect(background_effect)
            if bg_explicit
            else None
        )
        clean_prev_bg = (
            self._sanitize_background_effect(prev_background_effect)
            if isinstance(prev_background_effect, dict)
            else None
        )

        fg_explicit = isinstance(foreground_effect, dict)
        clean_fg = (
            self._sanitize_foreground_effect(foreground_effect)
            if fg_explicit
            else None
        )
        clean_prev_fg = (
            self._sanitize_foreground_effect(prev_foreground_effect)
            if isinstance(prev_foreground_effect, dict)
            else None
        )

        clean_color = self._sanitize_color_config(color) if isinstance(color, dict) else None
        clean_bb = (
            self._sanitize_blackborder_config(blackborderdetector)
            if isinstance(blackborderdetector, dict)
            else None
        )
        clean_smoothing = (
            self._sanitize_smoothing_config(smoothing)
            if isinstance(smoothing, dict)
            else None
        )
        clean_prev_color = self._sanitize_color_config(prev_color) if isinstance(prev_color, dict) else None
        clean_prev_bb = (
            self._sanitize_blackborder_config(prev_blackborder)
            if isinstance(prev_blackborder, dict)
            else None
        )
        clean_prev_smoothing = (
            self._sanitize_smoothing_config(prev_smoothing)
            if isinstance(prev_smoothing, dict)
            else None
        )

        if isinstance(diff, dict):
            do_led = bool(diff.get("led_enabled_changed", False))
            do_mapping = bool(led_enabled and clean_color is not None and diff.get("mapping_changed", False))
            do_adjustment = bool(led_enabled and clean_color is not None and diff.get("adjustment_changed", False))
            do_sm_enable = bool(led_enabled and clean_smoothing is not None and diff.get("sm_enable_changed", False))
            do_bb_enable = bool(led_enabled and clean_bb is not None and diff.get("bb_enable_changed", False))
            do_hdr = bool(
                led_enabled
                and hdr is not None
                and diff.get("hdr_live_changed", diff.get("hdr_changed", False))
            )
            do_sm_time = bool(
                led_enabled
                and clean_smoothing is not None
                and clean_smoothing.get("enable", True)
                and diff.get("sm_time_changed", False)
            )
            do_bg = bool(led_enabled and clean_bg is not None and diff.get("bg_live_changed", False))
            needs_setconfig = bool(
                led_enabled
                and (
                    diff.get("color_changed", False)
                    or diff.get("smoothing_changed", False)
                    or diff.get("bb_changed", False)
                    or diff.get("bg_db_changed", False)
                    or diff.get("hdr_db_changed", diff.get("hdr_changed", False))
                    or (clean_fg is not None and (clean_prev_fg is None or clean_fg != clean_prev_fg))
                )
            )
        else:
            do_led = True
            do_mapping = bool(led_enabled and clean_color is not None)
            do_adjustment = bool(led_enabled and clean_color is not None)
            do_sm_enable = bool(led_enabled and clean_smoothing is not None)
            do_bb_enable = bool(led_enabled and clean_bb is not None)
            do_hdr = bool(led_enabled and hdr is not None)
            do_sm_time = bool(led_enabled and clean_smoothing is not None)
            do_bg = bool(led_enabled and clean_bg is not None)
            needs_setconfig = False
            if clean_color is not None and (clean_prev_color is None or clean_color != clean_prev_color):
                needs_setconfig = True
            if clean_bb is not None and (clean_prev_bb is None or clean_bb != clean_prev_bb):
                needs_setconfig = True
            if clean_smoothing is not None and (clean_prev_smoothing is None or clean_smoothing != clean_prev_smoothing):
                needs_setconfig = True
            if clean_bg is not None and (clean_prev_bg is None or clean_bg != clean_prev_bg):
                needs_setconfig = True
            if clean_fg is not None and (clean_prev_fg is None or clean_fg != clean_prev_fg):
                needs_setconfig = True
            if hdr is not None and (prev_hdr is None or bool(hdr) != bool(prev_hdr)):
                needs_setconfig = True

        do_fg = clean_fg is not None
        any_live_cmd = bool(
            do_led
            or do_mapping
            or do_adjustment
            or do_sm_enable
            or do_bb_enable
            or do_hdr
            or do_sm_time
            or do_bg
            or do_fg
        )
        try_setconfig = bool(led_enabled and needs_setconfig and not self._setconfig_unauth_logged)

        if not (any_live_cmd or try_setconfig):
            return {
                "rpc_ok": True,
                "needs_setconfig": bool(led_enabled and needs_setconfig),
                "setconfig_applied": False,
                "hdr_live_ok": not do_hdr,
                "skipped": True,
            }

        sock = self._open_rpc_socket(host=target_host, port=rpc_port)
        if sock is None:
            decky.logger.warning(
                f"[HyperLED] HyperHDR JSONServer RPC connection failed on {target_host}:{rpc_port}"
            )
            return {
                "rpc_ok": False,
                "needs_setconfig": bool(led_enabled and needs_setconfig),
                "setconfig_applied": False,
                "hdr_live_ok": False,
            }

        try:
            any_ok = False
            hdr_live_ok = False

            # 0. Toggle LEDDEVICE component state (Off vs On) only when changed
            if do_led:
                led_resp = self._rpc_call(
                    sock,
                    {
                        "command": "componentstate",
                        "tan": 10,
                        "componentstate": {
                            "component": "LEDDEVICE",
                            "state": bool(led_enabled),
                        },
                    },
                    expected_command="componentstate",
                    expected_tan=10,
                )
                if led_resp.get("success", False):
                    any_ok = True

            if not led_enabled:
                return {
                    "rpc_ok": any_ok or not do_led,
                    "needs_setconfig": False,
                    "setconfig_applied": True,
                    "hdr_live_ok": False,
                }

            # 1. Live color adjustment & imageToLedMappingType (processing)
            if clean_color is not None:
                channels = clean_color.get("channelAdjustment")
                if (
                    do_adjustment
                    and isinstance(channels, list)
                    and channels
                    and isinstance(channels[0], dict)
                ):
                    ch0 = channels[0]
                    adj_payload: dict = {}

                    for bool_key in ("classic_config", "backlightColored"):
                        if bool_key in ch0:
                            adj_payload[bool_key] = bool(ch0[bool_key])

                    if "temperatureSetting" in ch0 and ch0["temperatureSetting"] is not None:
                        temp_val = str(ch0["temperatureSetting"]).strip().lower()
                        if temp_val in ALLOWED_TEMP_SETTINGS:
                            adj_payload["temperatureSetting"] = temp_val
                        else:
                            decky.logger.warning(
                                f"[HyperLED] Ignoring invalid temperatureSetting {ch0['temperatureSetting']!r}"
                            )
                    for float_key in (
                        "temperatureRed",
                        "temperatureGreen",
                        "temperatureBlue",
                        "gamma",
                        "luminanceGain",
                        "saturationGain",
                        "backlightThreshold",
                        "scaleOutput",
                        "powerLimit",
                    ):
                        if float_key in ch0:
                            adj_payload[float_key] = float(ch0[float_key])

                    for rgb_key in (
                        "red",
                        "green",
                        "blue",
                        "cyan",
                        "magenta",
                        "yellow",
                        "white",
                        "black",
                    ):
                        val = ch0.get(rgb_key)
                        if isinstance(val, list) and len(val) >= 3:
                            adj_payload[rgb_key] = [
                                max(0, min(255, int(val[0]))),
                                max(0, min(255, int(val[1]))),
                                max(0, min(255, int(val[2]))),
                            ]

                    if adj_payload:
                        adj_resp = self._rpc_call(
                            sock,
                            {
                                "command": "adjustment",
                                "tan": 2,
                                "adjustment": adj_payload,
                            },
                            expected_command="adjustment",
                            expected_tan=2,
                        )
                        if adj_resp.get("success", False):
                            any_ok = True

                # Send processing after adjustment because HyperHDR's updateAdjustments emits
                # COLOR without imageToLedMappingType, resetting unicolor_mean to advanced.
                if do_mapping or (
                    do_adjustment and clean_color.get("imageToLedMappingType") != "advanced"
                ):
                    proc_resp = self._rpc_call(
                        sock,
                        {
                            "command": "processing",
                            "mappingType": clean_color["imageToLedMappingType"],
                            "tan": 11,
                        },
                        expected_command="processing",
                        expected_tan=11,
                    )
                    if proc_resp.get("success", False):
                        any_ok = True

            # 2. Live smoothing & blackborder component toggles
            if do_sm_enable and clean_smoothing is not None:
                sm_resp = self._rpc_call(
                    sock,
                    {
                        "command": "componentstate",
                        "tan": 5,
                        "componentstate": {
                            "component": "SMOOTHING",
                            "state": bool(clean_smoothing["enable"]),
                        },
                    },
                    expected_command="componentstate",
                    expected_tan=5,
                )
                if sm_resp.get("success", False):
                    any_ok = True

            if do_bb_enable and clean_bb is not None:
                bb_resp = self._rpc_call(
                    sock,
                    {
                        "command": "componentstate",
                        "tan": 3,
                        "componentstate": {
                            "component": "BLACKBORDER",
                            "state": bool(clean_bb["enable"]),
                        },
                    },
                    expected_command="componentstate",
                    expected_tan=3,
                )
                if bb_resp.get("success", False):
                    any_ok = True

            # 3. Merge into full HyperHDR config via getconfig before setconfig (only if permitted)
            setconfig_applied = False
            if try_setconfig:
                get_resp = self._rpc_call(
                    sock,
                    {"command": "config", "subcommand": "getconfig", "tan": 12},
                    expected_command="config-getconfig",
                    expected_tan=12,
                )
                if get_resp.get("success", False) and isinstance(get_resp.get("info"), dict):
                    merged_full_cfg = dict(get_resp["info"])
                    if clean_color is not None:
                        merged_full_cfg["color"] = self._merge_section_preserving_unknown_keys(
                            merged_full_cfg.get("color")
                            if isinstance(merged_full_cfg.get("color"), dict)
                            else None,
                            clean_color,
                        )
                    if clean_smoothing is not None:
                        existing_sm = (
                            merged_full_cfg.get("smoothing")
                            if isinstance(merged_full_cfg.get("smoothing"), dict)
                            else None
                        )
                        if (
                            isinstance(diff, dict)
                            and not clean_smoothing.get("enable", True)
                            and isinstance(existing_sm, dict)
                        ):
                            merged_full_cfg["smoothing"] = {**existing_sm, "enable": False}
                        else:
                            merged_full_cfg["smoothing"] = self._merge_section_preserving_unknown_keys(
                                existing_sm,
                                clean_smoothing,
                            )
                    if clean_bb is not None:
                        existing_bb = (
                            merged_full_cfg.get("blackborderdetector")
                            if isinstance(merged_full_cfg.get("blackborderdetector"), dict)
                            else None
                        )
                        if (
                            isinstance(diff, dict)
                            and not clean_bb.get("enable", True)
                            and isinstance(existing_bb, dict)
                        ):
                            merged_full_cfg["blackborderdetector"] = {**existing_bb, "enable": False}
                        else:
                            merged_full_cfg["blackborderdetector"] = self._merge_section_preserving_unknown_keys(
                                existing_bb,
                                clean_bb,
                            )
                    if clean_bg is not None:
                        merged_full_cfg["backgroundEffect"] = self._merge_section_preserving_unknown_keys(
                            merged_full_cfg.get("backgroundEffect")
                            if isinstance(merged_full_cfg.get("backgroundEffect"), dict)
                            else None,
                            clean_bg,
                        )
                    if clean_fg is not None:
                        merged_full_cfg["foregroundEffect"] = self._merge_section_preserving_unknown_keys(
                            merged_full_cfg.get("foregroundEffect")
                            if isinstance(merged_full_cfg.get("foregroundEffect"), dict)
                            else None,
                            clean_fg,
                        )
                    if hdr is not None and (
                        not isinstance(diff, dict) or diff.get("hdr_db_changed", False)
                    ):
                        merged_full_cfg["flatbufServer"] = self._build_flatbuf_db_config(
                            merged_full_cfg.get("flatbufServer")
                            if isinstance(merged_full_cfg.get("flatbufServer"), dict)
                            else None,
                            hdr_override=bool(hdr),
                        )

                    set_resp = self._rpc_call(
                        sock,
                        {
                            "command": "config",
                            "subcommand": "setconfig",
                            "tan": 4,
                            "config": merged_full_cfg,
                        },
                        expected_command="config-setconfig",
                        expected_tan=4,
                    )
                    if set_resp.get("success", False):
                        any_ok = True
                        setconfig_applied = True
                    elif set_resp.get("error") == "No Authorization":
                        if not self._setconfig_unauth_logged:
                            self._setconfig_unauth_logged = True
                            decky.logger.debug(
                                f"[HyperLED] setconfig not permitted by HyperHDR JsonServer: {set_resp}"
                            )
                    else:
                        decky.logger.warning(f"[HyperLED] setconfig returned failure: {set_resp}")
                elif get_resp.get("error") == "No Authorization":
                    if not self._setconfig_unauth_logged:
                        self._setconfig_unauth_logged = True
                        decky.logger.debug(
                            f"[HyperLED] getconfig/setconfig requires admin authorization on HyperHDR JsonServer: {get_resp}"
                        )
                else:
                    decky.logger.warning(f"[HyperLED] getconfig failed before setconfig: {get_resp}")

            # 3b. Live HDR tone mapping state (only when HDR changed)
            if do_hdr and hdr is not None:
                hdr_cmd: dict = {
                    "command": "videomodehdr",
                    "HDR": 1 if bool(hdr) else 0,
                    "tan": 14,
                }
                if bool(hdr):
                    # Pass base filename without .zst so HyperHDR's LutLoader probes raw .3d then falls back to bundled .3d.zst
                    hdr_cmd["flatbuffers_user_lut_filename"] = "lut_lin_tables.3d"
                hdr_resp = self._rpc_call(
                    sock,
                    hdr_cmd,
                    expected_command="videomodehdr",
                    expected_tan=14,
                )
                if not hdr_resp.get("success", False) and "flatbuffers_user_lut_filename" in hdr_cmd:
                    # Retry without the LUT filename for upstream/older HyperHDR builds that reject extra fields.
                    hdr_resp = self._rpc_call(
                        sock,
                        {
                            "command": "videomodehdr",
                            "HDR": 1 if bool(hdr) else 0,
                            "tan": 14,
                        },
                        expected_command="videomodehdr",
                        expected_tan=14,
                    )
                if hdr_resp.get("success", False):
                    any_ok = True
                    hdr_live_ok = True

                hdr_comp_resp = self._rpc_call(
                    sock,
                    {
                        "command": "componentstate",
                        "tan": 15,
                        "componentstate": {
                            "component": "HDR",
                            "state": bool(hdr),
                        },
                    },
                    expected_command="componentstate",
                    expected_tan=15,
                )
                if hdr_comp_resp.get("success", False):
                    any_ok = True
                    hdr_live_ok = True
            elif not do_hdr:
                hdr_live_ok = True

            # Fallback live smoothing time update when config/setconfig is not available
            if not setconfig_applied and do_sm_time and clean_smoothing is not None:
                sm_time_resp = self._rpc_call(
                    sock,
                    {
                        "command": "smoothing",
                        "subcommand": "single",
                        "time": int(clean_smoothing["time_ms"]),
                        "tan": 13,
                    },
                    expected_command="smoothing",
                    expected_tan=13,
                )
                if sm_time_resp.get("success", False):
                    any_ok = True

            # 4. Activate or clear foreground (startup) effect when explicitly toggled/changed
            if clean_fg is not None:
                if self._send_foreground_effect_rpc(sock, clean_fg, clean_prev_fg):
                    any_ok = True

            # 5. Activate or clear background effect immediately in HyperHDR when changed
            if do_bg and clean_bg is not None:
                bg_priority = 240
                if clean_bg["enable"]:
                    if clean_bg["type"] == "color":
                        act_resp = self._rpc_call(
                            sock,
                            {
                                "command": "color",
                                "color": clean_bg["color"],
                                "priority": bg_priority,
                                "origin": "HyperLED",
                                "tan": 6,
                            },
                            expected_command="color",
                            expected_tan=6,
                        )
                    else:
                        act_resp = self._rpc_call(
                            sock,
                            {
                                "command": "effect",
                                "effect": {"name": clean_bg["effect"]},
                                "priority": bg_priority,
                                "origin": "HyperLED",
                                "tan": 6,
                            },
                            expected_command="effect",
                            expected_tan=6,
                        )
                    if act_resp.get("success", False):
                        any_ok = True
                    else:
                        decky.logger.warning(f"[HyperLED] backgroundEffect activate returned failure: {act_resp}")
                else:
                    clr_resp = self._rpc_call(
                        sock,
                        {
                            "command": "clear",
                            "priority": bg_priority,
                            "tan": 7,
                        },
                        expected_command="clear",
                        expected_tan=7,
                    )
                    if clr_resp.get("success", False):
                        any_ok = True

            return {
                "rpc_ok": any_ok or not any_live_cmd,
                "needs_setconfig": needs_setconfig,
                "setconfig_applied": setconfig_applied,
                "hdr_live_ok": hdr_live_ok,
            }
        except Exception as e:
            decky.logger.warning(
                f"[HyperLED] HyperHDR JSONServer RPC failed on {target_host}:{rpc_port}: {e}"
            )
            return {
                "rpc_ok": False,
                "needs_setconfig": needs_setconfig,
                "setconfig_applied": False,
                "hdr_live_ok": False,
            }
        finally:
            sock.close()

    def _set_hyperhdr_live_hdr_rpc(self, enable: bool) -> bool:
        """Toggle HyperHDR's live ``videomodehdr`` + ``HDR`` component over JSON-RPC.

        Used by automatic bridge HDR signal synchronization so entering or
        leaving HDR10/HLG updates HyperHDR's 3D LUT immediately without touching
        SQLite or re-applying unrelated profile sections.
        """
        target_host = str(self.config.get("host", "127.0.0.1")).strip() or "127.0.0.1"
        rpc_port = int(self.config.get("json_rpc_port", DEFAULT_JSONSERVER_PORT))
        sock = self._open_rpc_socket(host=target_host, port=rpc_port)
        if sock is None:
            return False
        try:
            hdr_cmd: dict = {
                "command": "videomodehdr",
                "HDR": 1 if bool(enable) else 0,
                "tan": 14,
            }
            if bool(enable):
                hdr_cmd["flatbuffers_user_lut_filename"] = "lut_lin_tables.3d"
            hdr_resp = self._rpc_call(
                sock,
                hdr_cmd,
                expected_command="videomodehdr",
                expected_tan=14,
            )
            if not hdr_resp.get("success", False) and "flatbuffers_user_lut_filename" in hdr_cmd:
                hdr_resp = self._rpc_call(
                    sock,
                    {
                        "command": "videomodehdr",
                        "HDR": 1 if bool(enable) else 0,
                        "tan": 14,
                    },
                    expected_command="videomodehdr",
                    expected_tan=14,
                )
            comp_resp = self._rpc_call(
                sock,
                {
                    "command": "componentstate",
                    "tan": 15,
                    "componentstate": {
                        "component": "HDR",
                        "state": bool(enable),
                    },
                },
                expected_command="componentstate",
                expected_tan=15,
            )
            return bool(hdr_resp.get("success", False) or comp_resp.get("success", False))
        except Exception as e:
            decky.logger.warning(f"[HyperLED] Live HDR RPC toggle failed: {e}")
            return False
        finally:
            sock.close()

    async def get_background_effect_status(self) -> dict:
        """Return whether backgroundEffect is active for the current game or default profile."""
        running_id = (self._active_game_app_id or "").strip()
        target_id = "default"
        if running_id and running_id != "default":
            try:
                if self._game_profile_path(running_id).is_file():
                    target_id = running_id
            except ValueError:
                pass

        try:
            profile = await self.get_game_profile(target_id)
        except Exception:
            return {"active": False, "source_name": "", "is_default": target_id == "default"}

        if profile.get("enabled", True) is False:
            return {"active": False, "source_name": "", "is_default": target_id == "default"}

        bg = profile.get("backgroundEffect")
        bg_enabled = bool(isinstance(bg, dict) and bg.get("enable"))
        if not bg_enabled:
            return {"active": False, "source_name": "", "is_default": target_id == "default"}

        source_name = (
            "Global profile"
            if target_id == "default"
            else str(profile.get("name") or f"App {target_id}")
        )
        return {
            "active": True,
            "source_name": source_name,
            "is_default": target_id == "default",
        }

    async def _sync_bridge_for_background_effect(
        self,
        bg_enabled: bool,
        label: str,
        led_enabled: bool = True,
        force_start_when_disabled: bool = False,
        already_locked: bool = False,
    ) -> None:
        """Stop bridge when backgroundEffect is enabled; restart it when disabled.

        HyperHDR video capture runs at a higher priority than background effects
        (priority 240), so the capture bridge must be paused for a background
        effect to be visible. ``_resume_bridge_on_bg_off`` remembers that we
        paused the bridge so disabling the background effect restores capture
        (unless blocked by ``disable_when_undocked``). Pass ``already_locked=True``
        when the caller already holds the non-reentrant ``_pipe_lock``.
        """
        self._ensure_locks()
        undocked_blocked = (
            bool(self.config.get("disable_when_undocked", False))
            and not self._is_docked()
        )
        if bg_enabled:
            if already_locked:
                if await self.status_pipe():
                    self._resume_bridge_on_bg_off = True
                    decky.logger.debug(
                        f"[HyperLED] Stopping bridge because backgroundEffect is enabled for '{label}'"
                    )
                    await self._stop_pipe_locked(apply_bg_effect=False)
            else:
                async with self._pipe_lock:
                    if await self.status_pipe():
                        self._resume_bridge_on_bg_off = True
                        decky.logger.debug(
                            f"[HyperLED] Stopping bridge because backgroundEffect is enabled for '{label}'"
                        )
                        await self._stop_pipe_locked(apply_bg_effect=False)
        else:
            should_start = (
                force_start_when_disabled
                or self._resume_bridge_on_bg_off
                or self._resume_bridge_on_dock
                or bool(self.config.get("autostart_bridge", False))
            )
            self._resume_bridge_on_bg_off = False
            if (
                led_enabled
                and should_start
                and not undocked_blocked
            ):
                self._resume_bridge_on_dock = False
                if already_locked:
                    if not await self.status_pipe():
                        decky.logger.debug(
                            f"[HyperLED] Starting bridge because backgroundEffect is disabled for '{label}'"
                        )
                        try:
                            res = await self._start_pipe_locked()
                            decky.logger.debug(f"[HyperLED] Bridge restore result: {res}")
                        except Exception as e:
                            decky.logger.error(
                                f"[HyperLED] Failed starting bridge after disabling backgroundEffect: {e}"
                            )
                else:
                    async with self._pipe_lock:
                        if not await self.status_pipe():
                            decky.logger.debug(
                                f"[HyperLED] Starting bridge because backgroundEffect is disabled for '{label}'"
                            )
                            try:
                                res = await self._start_pipe_locked()
                                decky.logger.debug(f"[HyperLED] Bridge restore result: {res}")
                            except Exception as e:
                                decky.logger.error(
                                    f"[HyperLED] Failed starting bridge after disabling backgroundEffect: {e}"
                                )

    async def _apply_active_background_effect(
        self,
        app_id: str | None = None,
        already_locked: bool = False,
    ) -> None:
        """Push active backgroundEffect state to HyperHDR when capture bridge pauses."""
        target_id = (
            app_id
            or self._active_applied_profile
            or (
                self._active_game_app_id
                if self._active_game_app_id
                and self._game_profile_path(self._active_game_app_id).is_file()
                else "default"
            )
        )
        try:
            profile = await self.get_game_profile(target_id)
        except Exception:
            return

        bg = profile.get("backgroundEffect")
        if not isinstance(bg, dict) or not bool(bg.get("enable")):
            return

        led_enabled = profile.get("enabled", True) is not False
        if not led_enabled:
            return

        clean_bg = self._sanitize_background_effect(bg)
        if (
            isinstance(self._live_applied_state, dict)
            and self._live_applied_state.get("bg_priority_active")
            and self._live_applied_state.get("backgroundEffect") == clean_bg
        ):
            return

        bg_only_diff = {
            "any_changed": True,
            "changed_labels": ["backgroundEffect"],
            "led_enabled_changed": False,
            "hdr_changed": False,
            "mapping_changed": False,
            "adjustment_changed": False,
            "sparse_changed": False,
            "color_changed": False,
            "sm_enable_changed": False,
            "sm_time_changed": False,
            "sm_restart_changed": False,
            "smoothing_changed": False,
            "bb_enable_changed": False,
            "bb_restart_changed": False,
            "bb_changed": False,
            "bg_live_changed": True,
            "bg_db_changed": False,
            "restart_needed_if_no_setconfig": False,
        }
        if await self._can_use_hyperhdr_rpc():
            rpc_res = await asyncio.to_thread(
                self._send_hyperhdr_json_rpc,
                None,
                None,
                None,
                None,
                None,
                True,
                None,
                None,
                clean_bg,
                None,
                None,
                None,
                None,
                bg_only_diff,
            )
            if rpc_res.get("rpc_ok", False) and isinstance(self._live_applied_state, dict):
                self._live_applied_state["backgroundEffect"] = clean_bg
                self._live_applied_state["bg_priority_active"] = True

