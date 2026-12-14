"""Local Web UI (``127.0.0.1:8095``) and SteamOS Desktop Mode tray manager mixin.

``WebTrayMixin`` is composed into ``Plugin`` in ``main.py`` and provides:

1. **Loopback Local Web UI (``127.0.0.1:<web_ui_port>``)**:
   Pure-stdlib ``asyncio`` HTTP + Server-Sent Events server protected by
   ``hyperled_core.WebAuthManager`` (single-use ``/auth?ticket=...`` launch
   tickets, ``HttpOnly; SameSite=Strict`` session cookies, 6-digit local PIN
   fallback, and strict ``Host``/``Origin`` CSRF & DNS-rebinding validation).
2. **Tray UNIX Control Socket (``$XDG_RUNTIME_DIR/hyperled/tray.sock``)**:
   ``0o600`` user-owned IPC endpoint consumed by ``bin/hyperled-tray`` to display
   live daemon/capture/profile state, mint one-time browser tickets, toggle
   HyperHDR and screen capture, cycle monitors, and switch profiles.
3. **SteamOS Desktop Mode Session Watcher & XDG Autostart Fallback**:
   Automatically starts ``bin/hyperled-tray`` when ``org.kde.StatusNotifierWatcher``
   is owned on the desktop user's session D-Bus (SteamOS Desktop Mode), stops it
   when toggled off or returning to Gaming Mode, and syncs
   ``~/.config/autostart/hyperled-tray.desktop`` so setup remains accessible in
   Desktop Mode even when Decky Loader itself is unavailable.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import sys
import urllib.parse
from pathlib import Path
from typing import Any


from hyperled_core import (
    SESSION_COOKIE_NAME,
    WebAuthManager,
    validate_http_host_and_origin,
)

from .hardware import read_drm_connector_display_names, strip_card_prefix
from .proc_compat import psutil

_WEBUI_STATIC_DIR = Path(__file__).resolve().parent / "webui_static"

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}

_WEB_RPC_ALLOWLIST = frozenset(
    {
        "status_running",
        "start_hyperhdr",
        "stop_hyperhdr",
        "status_pipe",
        "toggle_pipe",
        "pause_pipe",
        "get_bridge_status",
        "get_cpu_usage",
        "get_kms_monitors",
        "set_kms_monitor",
        "get_desktop_capture_info",
        "get_hardware_info",
        "get_config",
        "set_config",
        "get_available_effects",
        "get_startup_effect",
        "save_startup_effect",
        "get_background_effect_status",
        "get_active_profile_id",
        "get_profile_state",
        "set_profile_auto_mode",
        "create_named_profile",
        "list_detected_apps",
        "list_game_profiles",
        "get_game_profile",
        "save_game_profile",
        "delete_game_profile",
        "apply_game_profile",
        "apply_profile_to_game",
        "get_led_hardware_state",
        "discover_led_devices",
        "identify_led_device",
        "save_led_hardware_config",
        "run_rgb_wizard_stage",
        "complete_rgb_wizard",
        "test_led_layout_direction",
        "blink_physical_led",
        "stop_led_wizard_test",
        "sample_live_led_colors",
        "enable_live_leds_output",
        "sample_live_video_frame",
        "stop_live_video_stream",
        "get_hyperhdr_webui_info",
    }
)


class WebTrayMixin:
    """Mixin managing the embedded Local Web UI server and SteamOS Desktop Mode tray."""

    def _init_web_tray_state(self) -> None:
        self._web_auth = WebAuthManager()
        self._web_server: asyncio.AbstractServer | None = None
        self._active_web_ui_port: int = 0
        self._web_sse_queues: set[asyncio.Queue] = set()
        self._pin_file_path: Path | None = None

        self._tray_ipc_server: asyncio.AbstractServer | None = None
        self._tray_sock_path: str = ""
        self.tray_proc: asyncio.subprocess.Process | None = None
        self._tray_log_task: asyncio.Task | None = None
        self._tray_monitor_task: asyncio.Task | None = None
        self._tray_stopping: bool = False
        self._tray_lock: asyncio.Lock | None = None
        self._tray_script: Path = Path(__file__).resolve().parent / "tray_helper.py"
        self._tray_pid_path: Path | None = None

    def _ensure_web_tray_locks(self) -> None:
        if self._tray_lock is None:
            self._tray_lock = asyncio.Lock()

    def _resolve_private_ipc_dir(self) -> Path:
        """Return the ``0o700`` user-owned directory under ``/run/user/<uid>/hyperled`` or ``/tmp``."""
        sock_file = Path(self._resolve_private_flatbuf_socket_path())
        return sock_file.parent

    def _write_local_pin_file(self) -> Path:
        """Mint/refresh a 6-digit local fallback PIN in a ``0o600`` user-owned runtime file."""
        ipc_dir = self._resolve_private_ipc_dir()
        pin_code = self._web_auth.mint_pairing_pin(ttl_s=365 * 24 * 3600.0)
        pin_path = ipc_dir / "webui-pin.txt"
        tmp = pin_path.with_suffix(".tmp")
        uid, gid, _, _ = self._resolve_user_identity()
        try:
            tmp.write_text(f"{pin_code}\n", encoding="utf-8")
            os.chmod(tmp, 0o600)
            if os.geteuid() == 0 and (uid != 0 or gid != 0):
                try:
                    os.chown(tmp, uid, gid)
                except OSError:
                    pass
            os.replace(tmp, pin_path)
        except Exception:
            tmp.unlink(missing_ok=True)
        self._pin_file_path = pin_path
        return pin_path

    # ---------------------------------------------------
    # Local Web UI HTTP & SSE Server (127.0.0.1)
    # ---------------------------------------------------

    async def _start_local_web_server(self) -> None:
        """Bind the Local Web UI HTTP server strictly to ``127.0.0.1``."""
        await self._stop_local_web_server()
        preferred_port = int(self.config.get("web_ui_port", 8095) or 8095)
        try:
            self._write_local_pin_file()
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] PIN file creation skipped: {e}")

        for candidate_port in (preferred_port, 0):
            try:
                srv = await asyncio.start_server(
                    self._handle_web_http_client,
                    host="127.0.0.1",
                    port=candidate_port,
                )
                self._web_server = srv
                sockets = srv.sockets or ()
                self._active_web_ui_port = (
                    int(sockets[0].getsockname()[1]) if sockets else preferred_port
                )
                self.host.logger.info(
                    f"[HyperLED] Local Web UI listening on http://127.0.0.1:{self._active_web_ui_port}"
                )
                return
            except OSError as e:
                if candidate_port == preferred_port:
                    self.host.logger.warning(
                        f"[HyperLED] Port 127.0.0.1:{preferred_port} busy ({e}); falling back to ephemeral loopback port"
                    )
                else:
                    self.host.logger.error(f"[HyperLED] Failed starting Local Web UI server: {e}")

    async def _stop_local_web_server(self) -> None:
        for q in list(self._web_sse_queues):
            try:
                q.put_nowait(None)
            except Exception:
                pass
        self._web_sse_queues.clear()

        if self._web_server is not None:
            self._web_server.close()
            try:
                await asyncio.wait_for(self._web_server.wait_closed(), timeout=2.0)
            except Exception:
                pass
            self._web_server = None
            self._active_web_ui_port = 0

        if self._pin_file_path is not None:
            try:
                self._pin_file_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _mint_web_ui_launch_url(self, fragment: str = "profile") -> str:
        port = self._active_web_ui_port or int(self.config.get("web_ui_port", 8095) or 8095)
        ticket = self._web_auth.mint_ticket()
        clean_frag = "".join(
            ch for ch in str(fragment or "profile").strip() if ch.isalnum() or ch in ("-", "_")
        ) or "profile"
        return f"http://127.0.0.1:{port}/auth?ticket={ticket}&tab={clean_frag}#{clean_frag}"

    async def get_web_ui_launch_url(self, fragment: str = "profile") -> dict[str, Any]:
        """Frontend RPC: mint a single-use authenticated Local Web UI URL."""
        if self._web_server is None:
            await self._start_local_web_server()
        port = self._active_web_ui_port or int(self.config.get("web_ui_port", 8095) or 8095)
        return {
            "url": self._mint_web_ui_launch_url(fragment),
            "port": port,
        }

    def _broadcast_web_sse_status(self, payload: dict[str, Any]) -> None:
        if not self._web_sse_queues:
            return
        msg = json.dumps({"event": "hyperled_status_changed", "payload": payload})
        for q in list(self._web_sse_queues):
            if q.full():
                try:
                    q.get_nowait()
                except Exception:
                    pass
            try:
                q.put_nowait(msg)
            except Exception:
                pass

    @staticmethod
    def _extract_cookie(cookie_header: str | None, name: str) -> str:
        if not cookie_header:
            return ""
        for part in cookie_header.split(";"):
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            if k.strip() == name:
                return v.strip()
        return ""

    @staticmethod
    async def _send_http_response(
        writer: asyncio.StreamWriter,
        status: str,
        body: bytes,
        content_type: str = "application/json; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        headers = [
            f"HTTP/1.1 {status}",
            f"Content-Type: {content_type}",
            f"Content-Length: {len(body)}",
            "Cache-Control: no-store",
            "X-Content-Type-Options: nosniff",
            "X-Frame-Options: DENY",
            "Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'",
            "Connection: close",
        ]
        for hk, hv in extra_headers or ():
            headers.append(f"{hk}: {hv}")
        raw_head = ("\r\n".join(headers) + "\r\n\r\n").encode("utf-8")
        writer.write(raw_head + body)
        await writer.drain()

    async def _handle_web_http_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
            if len(raw_head) > 16384:
                await self._send_http_response(
                    writer, "431 Request Header Fields Too Large", b'{"ok":false}'
                )
                return

            head_text = raw_head.decode("iso-8859-1", errors="replace")
            lines = head_text.split("\r\n")
            req_line = lines[0].split()
            if len(req_line) < 2:
                return
            method = req_line[0].upper()
            raw_target = req_line[1]

            headers: dict[str, str] = {}
            for hline in lines[1:]:
                if ":" in hline:
                    hk, hv = hline.split(":", 1)
                    headers[hk.strip().lower()] = hv.strip()

            active_port = self._active_web_ui_port or int(self.config.get("web_ui_port", 8095) or 8095)
            ok_origin, origin_reason = validate_http_host_and_origin(
                headers,
                allowed_port=active_port,
            )
            if not ok_origin:
                await self._send_http_response(
                    writer,
                    "403 Forbidden",
                    json.dumps({"ok": False, "error": origin_reason}).encode("utf-8"),
                )
                return

            parsed_url = urllib.parse.urlsplit(raw_target)
            path = parsed_url.path or "/"
            query = urllib.parse.parse_qs(parsed_url.query)

            content_len = 0
            if "content-length" in headers:
                try:
                    content_len = max(0, int(headers["content-length"]))
                except ValueError:
                    content_len = 0
            if content_len > 262144:
                await self._send_http_response(
                    writer, "413 Payload Too Large", b'{"ok":false,"error":"Body too large"}'
                )
                return
            body_bytes = (
                await asyncio.wait_for(reader.readexactly(content_len), timeout=10.0)
                if content_len > 0
                else b""
            )

            is_authed = self._web_auth.is_request_authorized(headers, peer_ip="127.0.0.1")

            # 1. One-time launch ticket exchange -> HttpOnly cookie + 303 redirect
            if method == "GET" and path == "/auth":
                ticket = (query.get("ticket") or [""])[0].strip()
                new_sid = self._web_auth.redeem_ticket(ticket)
                if not new_sid:
                    await self._send_http_response(
                        writer,
                        "401 Unauthorized",
                        b"Invalid or expired launch ticket. Click the HyperLED tray icon again to open a fresh session.",
                        content_type="text/plain; charset=utf-8",
                    )
                    return
                cookie_val = self._web_auth.build_session_cookie_header(new_sid)
                raw_tab = (query.get("tab") or [""])[0].strip()
                clean_tab = "".join(
                    ch for ch in raw_tab if ch.isalnum() or ch in ("-", "_")
                )
                location_target = f"/#{clean_tab}" if clean_tab else "/"
                await self._send_http_response(
                    writer,
                    "303 See Other",
                    b"",
                    content_type="text/plain; charset=utf-8",
                    extra_headers=[("Set-Cookie", cookie_val), ("Location", location_target)],
                )
                return

            # 2. Session auth check & PIN exchange
            if method == "GET" and path == "/api/auth/status":
                pin_hint = str(self._pin_file_path) if self._pin_file_path else ""
                await self._send_http_response(
                    writer,
                    "200 OK",
                    json.dumps(
                        {
                            "ok": True,
                            "authenticated": is_authed,
                            "pin_hint_path": pin_hint,
                            "version": str(self.host.version),
                        }
                    ).encode("utf-8"),
                )
                return

            if method == "POST" and path == "/api/auth/pin":
                ctype = headers.get("content-type", "").lower()
                if "application/json" not in ctype:
                    await self._send_http_response(
                        writer, "415 Unsupported Media Type", b'{"ok":false,"error":"JSON required"}'
                    )
                    return
                payload = json.loads(body_bytes.decode("utf-8") or "{}")
                pin_val = str(payload.get("pin") or "").strip() if isinstance(payload, dict) else ""
                new_sid = self._web_auth.redeem_pairing_pin(pin_val)
                if not new_sid:
                    # If PIN expired, rotate PIN file on disk so user can recover
                    if self._pin_file_path is None or not self._pin_file_path.is_file():
                        self._write_local_pin_file()
                    await self._send_http_response(
                        writer,
                        "401 Unauthorized",
                        b'{"ok":false,"error":"Invalid or expired PIN"}',
                    )
                    return
                # Mint a fresh fallback PIN for future sessions
                self._write_local_pin_file()
                cookie_val = self._web_auth.build_session_cookie_header(new_sid)
                await self._send_http_response(
                    writer,
                    "200 OK",
                    b'{"ok":true}',
                    extra_headers=[("Set-Cookie", cookie_val)],
                )
                return

            # 3. Authenticated SSE live status stream
            if method == "GET" and path == "/api/events":
                if not is_authed:
                    await self._send_http_response(
                        writer, "401 Unauthorized", b'{"ok":false,"error":"Unauthorized"}'
                    )
                    return
                sse_head = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: text/event-stream; charset=utf-8\r\n"
                    "Cache-Control: no-cache, no-store\r\n"
                    "X-Content-Type-Options: nosniff\r\n"
                    "Connection: keep-alive\r\n\r\n"
                ).encode("utf-8")
                writer.write(sse_head)
                await writer.drain()

                q: asyncio.Queue = asyncio.Queue(maxsize=16)
                self._web_sse_queues.add(q)
                try:
                    init_payload = {
                        "running": await self.status_running(),
                        "bridge": await self.get_bridge_status(),
                        "bg_effect": await self.get_background_effect_status(),
                        "profile": await self.get_profile_state(),
                    }
                    init_msg = json.dumps(
                        {"event": "hyperled_status_changed", "payload": init_payload}
                    )
                    writer.write(f"data: {init_msg}\n\n".encode("utf-8"))
                    await writer.drain()

                    while not self._shutting_down:
                        try:
                            item = await asyncio.wait_for(q.get(), timeout=15.0)
                            if item is None:
                                break
                            writer.write(f"data: {item}\n\n".encode("utf-8"))
                        except asyncio.TimeoutError:
                            writer.write(b": keepalive\n\n")
                        await writer.drain()
                except (ConnectionError, OSError, asyncio.CancelledError):
                    pass
                finally:
                    self._web_sse_queues.discard(q)
                return

            # 4. Authenticated JSON-RPC bridge (/api/rpc)
            if method == "POST" and path == "/api/rpc":
                if not is_authed:
                    await self._send_http_response(
                        writer, "401 Unauthorized", b'{"ok":false,"error":"Unauthorized"}'
                    )
                    return
                ctype = headers.get("content-type", "").lower()
                if "application/json" not in ctype:
                    await self._send_http_response(
                        writer, "415 Unsupported Media Type", b'{"ok":false,"error":"JSON required"}'
                    )
                    return
                req_obj = json.loads(body_bytes.decode("utf-8") or "{}")
                if not isinstance(req_obj, dict):
                    await self._send_http_response(
                        writer, "400 Bad Request", b'{"ok":false,"error":"Invalid JSON object"}'
                    )
                    return
                rpc_method = str(req_obj.get("method") or "").strip()
                rpc_args = req_obj.get("args")
                if rpc_method not in _WEB_RPC_ALLOWLIST:
                    await self._send_http_response(
                        writer,
                        "403 Forbidden",
                        json.dumps({"ok": False, "error": f"Disallowed RPC method: {rpc_method}"}).encode("utf-8"),
                    )
                    return
                if rpc_args is None:
                    args_list: list[Any] = []
                elif isinstance(rpc_args, list):
                    args_list = rpc_args
                else:
                    await self._send_http_response(
                        writer, "400 Bad Request", b'{"ok":false,"error":"args must be a list"}'
                    )
                    return

                try:
                    target_fn = getattr(self, rpc_method)
                    result = await target_fn(*args_list)
                    await self._send_http_response(
                        writer,
                        "200 OK",
                        json.dumps({"ok": True, "result": result}).encode("utf-8"),
                    )
                except Exception as e:
                    await self._send_http_response(
                        writer,
                        "400 Bad Request",
                        json.dumps({"ok": False, "error": str(e)}).encode("utf-8"),
                    )
                return

            # 5. Static Web UI assets
            if method == "GET":
                rel_name = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
                base_dir = _WEBUI_STATIC_DIR.resolve()
                candidate = (base_dir / rel_name).resolve()
                if not candidate.is_relative_to(base_dir) or not candidate.is_file():
                    await self._send_http_response(
                        writer,
                        "404 Not Found",
                        b"Not Found",
                        content_type="text/plain; charset=utf-8",
                    )
                    return
                mime = _MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
                await self._send_http_response(
                    writer,
                    "200 OK",
                    candidate.read_bytes(),
                    content_type=mime,
                )
                return

            await self._send_http_response(
                writer, "405 Method Not Allowed", b'{"ok":false,"error":"Method not allowed"}'
            )
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError):
            pass
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] Local Web UI request error: {e}")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    # ---------------------------------------------------
    # Tray Control UNIX Socket & Desktop Mode Watcher
    # ---------------------------------------------------

    @staticmethod
    def _clean_tray_field(text: str) -> str:
        return (
            str(text or "")
            .replace("\t", " ")
            .replace("\n", " ")
            .replace("\r", " ")
            .replace("|", "/")
            .replace(":", " -")
            .strip()
        )

    def _resolve_tray_socket_path(self) -> Path:
        return self._resolve_private_ipc_dir() / "tray.sock"

    async def _start_tray_ipc_server(self) -> None:
        await self._stop_tray_ipc_server()
        sock_path = self._resolve_tray_socket_path()
        self._tray_sock_path = str(sock_path)
        try:
            st = os.lstat(sock_path)
            if stat.S_ISSOCK(st.st_mode):
                sock_path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass

        uid, gid, _, _ = self._resolve_user_identity()
        srv = await asyncio.start_unix_server(
            self._handle_tray_ipc_client,
            path=str(sock_path),
        )
        try:
            os.chmod(sock_path, 0o600)
            if os.geteuid() == 0 and (uid != 0 or gid != 0):
                os.chown(sock_path, uid, gid)
        except OSError as e:
            self.host.logger.debug(f"[HyperLED] chmod/chown tray.sock skipped: {e}")
        self._tray_ipc_server = srv

    async def _stop_tray_ipc_server(self) -> None:
        if self._tray_ipc_server is not None:
            self._tray_ipc_server.close()
            try:
                await asyncio.wait_for(self._tray_ipc_server.wait_closed(), timeout=2.0)
            except Exception:
                pass
            self._tray_ipc_server = None
        if self._tray_sock_path:
            try:
                Path(self._tray_sock_path).unlink(missing_ok=True)
            except OSError:
                pass

    async def _build_tray_status_snapshot(self) -> dict[str, Any]:
        """Collect live daemon, capture, profile, and autodetected monitor state for the tray."""
        hdr_on = bool(await self.status_running())
        pipe_on = bool(await self.status_pipe())
        bridge_alive = bool(self._bridge_process_alive())
        paused = bool(bridge_alive and not pipe_on)
        active_id = self._resolve_active_profile_id()
        profs = await self.list_game_profiles()
        if not any(p.get("app_id") == "default" for p in profs):
            profs = [{"app_id": "default", "name": "Global profile"}, *profs]

        active_name = "Global profile"
        profile_items: list[dict[str, str]] = []
        for p in profs:
            pid = str(p.get("app_id") or "").strip()
            if not pid:
                continue
            pname = (
                "Global profile"
                if pid == "default"
                else (str(p.get("name") or pid).strip() or pid)
            )
            if pid == active_id:
                active_name = pname
            profile_items.append({"id": pid, "name": pname})

        profile_items.sort(
            key=lambda p: (
                0 if p["id"] == "default" else 1,
                p["name"].lower(),
                p["id"],
            )
        )
        selected_monitor = self._get_effective_kms_monitor()
        bridge_st = await self._query_bridge_status() if bridge_alive else None
        live_monitor = (
            str(bridge_st.get("monitor") or "").strip()
            if isinstance(bridge_st, dict)
            else ""
        )
        detected_connectors = await self.get_kms_monitors()
        display_names = await asyncio.to_thread(read_drm_connector_display_names)
        has_internal = bool(self._has_internal_panel())

        monitor_policies: list[dict[str, str]] = [
            {"id": "auto", "label": "Auto (Prefer External)"},
            {"id": "external", "label": "External Display"},
        ]
        if has_internal or selected_monitor.lower() == "internal":
            monitor_policies.append({"id": "internal", "label": "Internal Display"})

        policy_ids = {item["id"].lower() for item in monitor_policies}
        detected_monitors: list[dict[str, Any]] = []
        for conn in detected_connectors:
            disp_name = (
                display_names.get(conn)
                or display_names.get(strip_card_prefix(conn))
                or ""
            )
            label = f"{conn} ({disp_name})" if disp_name else conn
            is_live = bool(
                pipe_on
                and live_monitor
                and (
                    live_monitor == conn
                    or strip_card_prefix(live_monitor) == strip_card_prefix(conn)
                )
            )
            detected_monitors.append(
                {
                    "id": conn,
                    "label": label,
                    "is_live": is_live,
                }
            )

        if (
            selected_monitor.lower() not in policy_ids
            and not any(m["id"] == selected_monitor for m in detected_monitors)
        ):
            detected_monitors.append(
                {
                    "id": selected_monitor,
                    "label": f"{selected_monitor} (Disconnected)",
                    "is_live": False,
                }
            )

        sel_lower = selected_monitor.lower()
        effective_conn = live_monitor or (
            detected_connectors[0]
            if sel_lower == "auto" and len(detected_connectors) == 1
            else ""
        )
        if sel_lower == "auto":
            monitor_summary = f"Auto ({effective_conn})" if effective_conn else "Auto"
        elif sel_lower == "external":
            monitor_summary = f"External ({live_monitor})" if live_monitor else "External"
        elif sel_lower == "internal":
            monitor_summary = f"Internal ({live_monitor})" if live_monitor else "Internal"
        else:
            disp_name = (
                display_names.get(selected_monitor)
                or display_names.get(strip_card_prefix(selected_monitor))
                or ""
            )
            monitor_summary = (
                f"{selected_monitor} ({disp_name})" if disp_name else selected_monitor
            )

        return {
            "hyperhdr": hdr_on,
            "pipe": pipe_on,
            "paused": paused,
            "active_profile": active_id,
            "active_profile_name": active_name,
            "profile_mode": "pinned" if getattr(self, "_manual_pinned_profile", "") else "auto",
            "auto_match_reason": str(getattr(self, "_auto_match_reason", "") or ""),
            "profiles": profile_items,
            "selected_monitor": selected_monitor,
            "live_monitor": live_monitor,
            "monitor_summary": monitor_summary,
            "monitor_policies": monitor_policies,
            "detected_monitors": detected_monitors,
        }

    async def _handle_tray_ipc_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=3.0)
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                return
            parts = line.split(None, 1)
            cmd = parts[0].upper()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd == "STATUS_JSON":
                snap = await self._build_tray_status_snapshot()
                payload = json.dumps(snap, separators=(",", ":"))
                writer.write(f"OK\t{payload}\n".encode("utf-8"))
                await writer.drain()
                return

            if cmd == "STATUS":
                snap = await self._build_tray_status_snapshot()
                hdr_on = 1 if snap["hyperhdr"] else 0
                pipe_on = 1 if snap["pipe"] else 0
                paused = 1 if snap["paused"] else 0
                active_id = str(snap["active_profile"])
                active_name = self._clean_tray_field(str(snap["active_profile_name"]))
                encoded_profs: list[str] = []
                for p in snap["profiles"][:20]:
                    pid = self._clean_tray_field(str(p.get("id") or ""))
                    pname = self._clean_tray_field(str(p.get("name") or pid))
                    if pid:
                        encoded_profs.append(f"{pid}:{pname}")

                reply = (
                    f"OK\thyperhdr={hdr_on}\tpipe={pipe_on}\tpaused={paused}\t"
                    f"active={self._clean_tray_field(active_id)}\t"
                    f"active_name={active_name}\t"
                    f"profiles={'|'.join(encoded_profs)}\n"
                )
                writer.write(reply.encode("utf-8"))
                await writer.drain()
                return

            if cmd == "TICKET":
                if self._web_server is None:
                    await self._start_local_web_server()
                url = self._mint_web_ui_launch_url(arg or "profile")
                writer.write(f"OK\t{url}\n".encode("utf-8"))
                await writer.drain()
                return

            if cmd == "OPEN_WEB":
                if self._web_server is None:
                    await self._start_local_web_server()
                url = self._mint_web_ui_launch_url(arg or "profile")
                asyncio.create_task(self._open_url_in_desktop_browser(url))
                writer.write(f"OK\t{url}\n".encode("utf-8"))
                await writer.drain()
                return

            if cmd == "TOGGLE_HYPERHDR":
                if await self.status_running():
                    await self.stop_hyperhdr()
                else:
                    await self.start_hyperhdr()
                writer.write(b"OK\n")
                await writer.drain()
                return

            if cmd == "TOGGLE_PIPE":
                await self.toggle_pipe()
                writer.write(b"OK\n")
                await writer.drain()
                return

            if cmd == "NEXT_MONITOR":
                await self.set_kms_monitor("next")
                writer.write(b"OK\n")
                await writer.drain()
                return

            if cmd == "SET_MONITOR" and arg:
                await self.set_kms_monitor(arg)
                writer.write(b"OK\n")
                await writer.drain()
                return

            if cmd == "APPLY_PROFILE" and arg:
                await self.apply_game_profile(arg, manual_override=True)
                writer.write(b"OK\n")
                await writer.drain()
                return

            if cmd == "SET_PROFILE_AUTO":
                await self.set_profile_auto_mode()
                writer.write(b"OK\n")
                await writer.drain()
                return

            writer.write(b"ERR unknown command\n")
            await writer.drain()
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] Tray IPC error: {e}")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    def _harvest_desktop_user_env(self, uid: int) -> dict[str, str]:
        """Extract graphical desktop session environment variables from the user's running desktop shell."""
        tier_a_names = frozenset(
            {
                "plasmashell",
                "kwin_wayland",
                "kwin_x11",
                "gnome-shell",
                "xfce4-session",
                "sway",
                "hyprland",
                "Hyprland",
                "cosmic-comp",
                "cinnamon",
                "mate-session",
                "lxqt-session",
            }
        )
        tier_b_names = frozenset(
            {
                "xdg-desktop-portal-kde",
                "xdg-desktop-portal-gtk",
                "xdg-desktop-portal-gnome",
                "xdg-desktop-portal",
                "kded6",
                "kded5",
            }
        )
        allowed_keys = (
            "DBUS_SESSION_BUS_ADDRESS",
            "DISPLAY",
            "WAYLAND_DISPLAY",
            "XAUTHORITY",
            "XDG_RUNTIME_DIR",
            "XDG_SESSION_TYPE",
            "XDG_CURRENT_DESKTOP",
            "XDG_SESSION_DESKTOP",
            "DESKTOP_SESSION",
            "KDE_FULL_SESSION",
            "KDE_SESSION_VERSION",
            "XDG_DATA_DIRS",
            "XDG_CONFIG_DIRS",
            "GTK_USE_PORTAL",
            "BROWSER",
            "PATH",
            "LANG",
        )

        harvested: dict[str, str] = {}
        if os.geteuid() == uid and not str(os.environ.get("WAYLAND_DISPLAY") or "").startswith(
            "gamescope"
        ):
            for k in allowed_keys:
                val = str(os.environ.get(k) or "").strip()
                if val:
                    harvested[k] = val

        tier_a_env: dict[str, str] | None = None
        tier_b_env: dict[str, str] | None = None
        proc_root = Path("/proc")
        if proc_root.is_dir():
            try:
                for entry in proc_root.iterdir():
                    pid_str = entry.name
                    if not pid_str.isdigit():
                        continue
                    try:
                        if os.stat(entry).st_uid != uid:
                            continue
                        raw_cmd = (entry / "cmdline").read_bytes()
                    except OSError:
                        continue
                    if not raw_cmd:
                        continue
                    arg0 = raw_cmd.split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
                    exe_name = Path(arg0).name
                    if exe_name not in tier_a_names and exe_name not in tier_b_names:
                        continue
                    p_env = self._read_proc_environ(int(pid_str))
                    if not p_env:
                        continue
                    wl_disp = str(p_env.get("WAYLAND_DISPLAY") or "").strip()
                    if wl_disp.startswith("gamescope"):
                        continue
                    if exe_name in tier_a_names:
                        tier_a_env = p_env
                        break
                    if tier_b_env is None:
                        tier_b_env = p_env
            except OSError:
                pass

        chosen = tier_a_env or tier_b_env or {}
        for k in allowed_keys:
            val = str(chosen.get(k) or "").strip()
            if val:
                harvested[k] = val
        return harvested

    @staticmethod
    def _merge_colon_paths(existing: str, required_paths: list[str]) -> str:
        seen: set[str] = set()
        merged: list[str] = []
        for raw_part in [*(existing.split(":") if existing else []), *required_paths]:
            part = raw_part.strip()
            if part and part not in seen:
                seen.add(part)
                merged.append(part)
        return ":".join(merged)

    def _get_desktop_session_popen_kwargs(
        self,
        *,
        capture_output: bool = False,
    ) -> dict[str, Any] | None:
        """Build subprocess kwargs targeting the desktop user's D-Bus and graphical session."""
        uid, gid, username, extra_groups = self._resolve_user_identity()
        runtime_dir = self._resolve_runtime_dir(uid)
        harvested = self._harvest_desktop_user_env(uid)

        dbus_addr = harvested.get("DBUS_SESSION_BUS_ADDRESS", "").strip()
        if not dbus_addr and runtime_dir is not None and (runtime_dir / "bus").exists():
            dbus_addr = f"unix:path={runtime_dir}/bus"
        if not dbus_addr:
            dbus_addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "").strip()
        if not dbus_addr:
            return None

        resolved_user = str(username or self.host.user or "deck")
        env: dict[str, str] = dict(harvested)
        env["HOME"] = str(self.user_home)
        env["USER"] = resolved_user
        env["LOGNAME"] = resolved_user
        env["LANG"] = harvested.get("LANG") or os.environ.get("LANG") or "en_US.UTF-8"
        env["DBUS_SESSION_BUS_ADDRESS"] = dbus_addr
        env["PATH"] = self._merge_colon_paths(
            harvested.get("PATH", ""),
            [
                str(self.user_home / ".local/bin"),
                str(self.user_home / ".local/share/flatpak/exports/bin"),
                "/var/lib/flatpak/exports/bin",
                "/usr/local/sbin",
                "/usr/local/bin",
                "/usr/sbin",
                "/usr/bin",
                "/sbin",
                "/bin",
            ],
        )
        env["XDG_DATA_DIRS"] = self._merge_colon_paths(
            harvested.get("XDG_DATA_DIRS", ""),
            [
                str(self.user_home / ".local/share/flatpak/exports/share"),
                "/var/lib/flatpak/exports/share",
                "/usr/local/share",
                "/usr/share",
            ],
        )

        if runtime_dir is not None:
            env["XDG_RUNTIME_DIR"] = str(runtime_dir)
            if not env.get("WAYLAND_DISPLAY"):
                for wl_cand in sorted(runtime_dir.glob("wayland-*")):
                    if wl_cand.suffix == ".lock" or wl_cand.name.startswith("gamescope"):
                        continue
                    if wl_cand.is_socket():
                        env["WAYLAND_DISPLAY"] = wl_cand.name
                        env.setdefault("XDG_SESSION_TYPE", "wayland")
                        break

        if not env.get("DISPLAY"):
            os_disp = os.environ.get("DISPLAY", "").strip()
            if os_disp and not str(os.environ.get("WAYLAND_DISPLAY") or "").startswith("gamescope"):
                env["DISPLAY"] = os_disp
            else:
                x11_dir = Path("/tmp/.X11-unix")
                if x11_dir.is_dir():
                    for xsock in sorted(x11_dir.glob("X*")):
                        num = xsock.name[1:]
                        if num.isdigit():
                            env["DISPLAY"] = f":{num}"
                            break

        if env.get("DISPLAY") and not env.get("XAUTHORITY"):
            if runtime_dir is not None:
                for xauth_cand in sorted(runtime_dir.glob("xauth_*")):
                    if xauth_cand.is_file():
                        env["XAUTHORITY"] = str(xauth_cand)
                        break
            if not env.get("XAUTHORITY") and (self.user_home / ".Xauthority").is_file():
                env["XAUTHORITY"] = str(self.user_home / ".Xauthority")

        kwargs: dict[str, Any] = {
            "cwd": str(self.user_home),
            "env": env,
            "stdout": asyncio.subprocess.PIPE if capture_output else asyncio.subprocess.DEVNULL,
            "stderr": asyncio.subprocess.STDOUT if capture_output else asyncio.subprocess.DEVNULL,
            "start_new_session": True,
        }
        if os.geteuid() == 0 and (uid != 0 or gid != 0):
            kwargs["user"] = uid
            kwargs["group"] = gid
            if extra_groups is not None:
                kwargs["extra_groups"] = extra_groups
        return kwargs

    @staticmethod
    async def _reap_detached_proc(proc: asyncio.subprocess.Process) -> None:
        try:
            await proc.wait()
        except Exception:
            pass

    def _build_url_opener_commands(
        self,
        env: dict[str, str],
        url: str,
    ) -> list[tuple[str, list[str], float]]:
        """Build ordered fallback commands to open ``url`` in the desktop user's browser."""
        search_path = env.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
        candidates: list[tuple[str, list[str], float]] = []

        desktop_lower = (
            f"{env.get('XDG_CURRENT_DESKTOP', '')} {env.get('DESKTOP_SESSION', '')}".lower()
        )
        is_kde = "kde" in desktop_lower or "plasma" in desktop_lower or bool(
            env.get("KDE_FULL_SESSION")
        )
        if is_kde:
            kde_ver = env.get("KDE_SESSION_VERSION", "").strip()
            kde_bins = (
                ("kde-open5", "kde-open")
                if kde_ver == "5"
                else ("kde-open", "kde-open5")
            )
            for kbin in kde_bins:
                resolved = shutil.which(kbin, path=search_path)
                if resolved:
                    candidates.append((kbin, [resolved, url], 1.5))
            for kio in ("kioclient", "kioclient5"):
                resolved = shutil.which(kio, path=search_path)
                if resolved:
                    candidates.append((kio, [resolved, "exec", url], 1.5))

        gio_bin = shutil.which("gio", path=search_path)
        if gio_bin:
            candidates.append(("gio open", [gio_bin, "open", url], 1.5))

        xdg_bin = shutil.which("xdg-open", path=search_path)
        if xdg_bin:
            candidates.append(("xdg-open", [xdg_bin, url], 1.0))

        for bname in (
            "firefox",
            "chromium",
            "chromium-browser",
            "google-chrome-stable",
            "google-chrome",
            "brave-browser",
            "brave",
            "microsoft-edge-stable",
            "microsoft-edge",
            "vivaldi-stable",
            "vivaldi",
            "zen-browser",
            "falkon",
            "epiphany",
            "konqueror",
        ):
            resolved = shutil.which(bname, path=search_path)
            if resolved:
                candidates.append((bname, [resolved, url], 1.0))

        flatpak_bin = shutil.which("flatpak", path=search_path)
        if flatpak_bin:
            for app_id in (
                "org.mozilla.firefox",
                "com.google.Chrome",
                "org.chromium.Chromium",
                "com.brave.Browser",
                "com.microsoft.Edge",
                "io.gitlab.librewolf-community",
                "app.zen_browser.zen",
                "org.kde.falkon",
                "com.vivaldi.Vivaldi",
            ):
                user_app = self.user_home / ".local/share/flatpak/app" / app_id
                sys_app = Path("/var/lib/flatpak/app") / app_id
                if user_app.is_dir() or sys_app.is_dir():
                    candidates.append(
                        (f"flatpak {app_id}", [flatpak_bin, "run", app_id, url], 1.5)
                    )

        gdbus_bin = shutil.which("gdbus", path=search_path)
        if gdbus_bin:
            candidates.append(
                (
                    "portal OpenURI",
                    [
                        gdbus_bin,
                        "call",
                        "--session",
                        "--dest",
                        "org.freedesktop.portal.Desktop",
                        "--object-path",
                        "/org/freedesktop/portal/desktop",
                        "--method",
                        "org.freedesktop.portal.OpenURI.OpenURI",
                        "",
                        url,
                        "{}",
                    ],
                    2.5,
                )
            )
        return candidates

    async def _open_url_in_desktop_browser(self, url: str) -> bool:
        """Open ``url`` in the desktop user's browser using a multi-tier launcher cascade."""
        if not url.startswith("http://127.0.0.1:"):
            return False
        base_kwargs = self._get_desktop_session_popen_kwargs(capture_output=False)
        if base_kwargs is None:
            self.host.logger.warning("[HyperLED] Cannot open browser: desktop D-Bus session unavailable")
            return False

        env = base_kwargs["env"]
        candidates = self._build_url_opener_commands(env, url)
        for label, argv, wait_s in candidates:
            exec_kwargs = dict(base_kwargs)
            exec_kwargs["stdin"] = asyncio.subprocess.DEVNULL
            exec_kwargs["stdout"] = asyncio.subprocess.DEVNULL
            exec_kwargs["stderr"] = asyncio.subprocess.PIPE
            try:
                proc = await asyncio.create_subprocess_exec(*argv, **exec_kwargs)
            except Exception as e:
                self.host.logger.debug(f"[HyperLED] Browser opener '{label}' exec failed: {e}")
                continue

            try:
                rc = await asyncio.wait_for(proc.wait(), timeout=wait_s)
            except asyncio.TimeoutError:
                # Direct browser / xdg-open wrapper stayed alive past startup check.
                if proc.stderr is not None:
                    try:
                        proc.stderr.feed_eof()
                    except Exception:
                        pass
                asyncio.create_task(self._reap_detached_proc(proc))
                self.host.logger.info(f"[HyperLED] Opened Local Web UI via {label}")
                return True

            err_text = ""
            if proc.stderr is not None:
                try:
                    raw_err = await asyncio.wait_for(proc.stderr.read(512), timeout=0.2)
                    err_text = raw_err.decode("utf-8", errors="replace").strip()
                except Exception:
                    pass
            if rc == 0:
                self.host.logger.info(f"[HyperLED] Opened Local Web UI via {label}")
                return True
            self.host.logger.debug(
                f"[HyperLED] Browser opener '{label}' exited with code {rc}: {err_text}"
            )

        self.host.logger.warning(
            "[HyperLED] Failed opening Local Web UI automatically; open http://127.0.0.1:"
            f"{self._active_web_ui_port or 8095} manually in a browser"
        )
        return False

    def _resolve_tray_command(self, env: dict[str, str]) -> list[str] | None:
        """Resolve the command list for launching the StatusNotifierItem tray helper."""
        if self._tray_script.is_file():
            search_path = env.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
            for cand in ("/usr/bin/python3", shutil.which("python3", path=search_path)):
                if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
                    return [str(cand), str(self._tray_script)]
            if Path(sys.executable).name.startswith("python"):
                return [sys.executable, str(self._tray_script)]
        if self.tray.is_file():
            return [str(self.tray)]
        return None

    async def _is_desktop_tray_host_active(self) -> bool:
        """Return True if ``org.kde.StatusNotifierWatcher`` is owned (SteamOS Desktop Mode)."""
        # In SteamOS Gaming Mode, gamescope-0 socket is active without a KDE StatusNotifierWatcher.
        kwargs = self._get_desktop_session_popen_kwargs()
        if kwargs is None:
            return False
        tray_cmd = self._resolve_tray_command(kwargs["env"])
        if not tray_cmd:
            return False
        try:
            proc = await asyncio.create_subprocess_exec(
                *tray_cmd,
                "-p",
                **kwargs,
            )
            rc = await asyncio.wait_for(proc.wait(), timeout=2.5)
            return rc == 0
        except Exception:
            return False

    def _sync_desktop_tray_autostart(self) -> None:
        """Create or remove ``~/.config/autostart/hyperled-tray.desktop`` matching ``desktop_tray_icon``.

        Ensures that if Decky Loader (``plugin_loader.service``) is stopped or
        unavailable when logging into SteamOS Desktop Mode, KDE Plasma still
        launches ``main.py --standalone-desktop`` so the user can configure LED
        hardware and profiles from the system tray.
        """
        autostart_dir = self.user_home / ".config" / "autostart"
        desktop_file = autostart_dir / "hyperled-tray.desktop"
        enabled = bool(self.config.get("desktop_tray_icon", True))

        if not enabled:
            try:
                desktop_file.unlink(missing_ok=True)
            except OSError as e:
                self.host.logger.debug(f"[HyperLED] Removing autostart desktop entry skipped: {e}")
            return

        main_py = self.plugin_dir / "main.py"
        if not main_py.is_file():
            return

        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=HyperLED Desktop Tray\n"
            "Comment=HyperLED system tray icon and Local Web UI fallback when Decky Loader is unavailable\n"
            f'Exec=/usr/bin/python3 "{main_py}" --standalone-desktop\n'
            "Terminal=false\n"
            "NoDisplay=true\n"
            "X-KDE-autostart-after=panel\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        try:
            autostart_dir.mkdir(parents=True, exist_ok=True)
            self._chown_to_user(autostart_dir)
            if desktop_file.is_file():
                try:
                    if desktop_file.read_text(encoding="utf-8") == content:
                        return
                except OSError:
                    pass
            tmp = desktop_file.with_suffix(".tmp")
            tmp.write_text(content, encoding="utf-8")
            os.chmod(tmp, 0o644)
            self._chown_to_user(tmp)
            os.replace(tmp, desktop_file)
        except OSError as e:
            self.host.logger.debug(f"[HyperLED] Syncing autostart desktop entry skipped: {e}")

    def _write_tray_pid_file(self, pid: int) -> None:
        try:
            pid_path = self._resolve_private_ipc_dir() / "tray.pid"
            pid_path.write_text(f"{int(pid)}\n", encoding="utf-8")
            os.chmod(pid_path, 0o600)
            uid, gid, _, _ = self._resolve_user_identity()
            if os.geteuid() == 0 and (uid != 0 or gid != 0):
                try:
                    os.chown(pid_path, uid, gid)
                except OSError:
                    pass
            self._tray_pid_path = pid_path
        except OSError:
            pass

    def _remove_tray_pid_file(self) -> None:
        for cand in (
            self._tray_pid_path,
            self._resolve_private_ipc_dir() / "tray.pid",
        ):
            if cand is not None:
                try:
                    cand.unlink(missing_ok=True)
                except OSError:
                    pass
        self._tray_pid_path = None

    @staticmethod
    def _is_matching_tray_cmdline(cmdline: list[str]) -> bool:
        if not cmdline:
            return False
        if "-p" in cmdline[1:]:
            return False
        exe_base = Path(cmdline[0]).name
        if exe_base == "hyperled-tray":
            return True
        if exe_base.startswith("python"):
            for arg in cmdline[1:]:
                if Path(arg).name in ("tray_helper.py", "hyperled-tray", "hyperled-tray.py"):
                    return True
        return False

    async def _kill_stale_tray_processes(self, exclude_pid: int | None = None) -> None:
        """Terminate any orphaned ``hyperled-tray`` / ``tray_helper.py`` processes across reloads."""
        my_pid = os.getpid()
        stale_pids: set[int] = set()

        pid_file = self._resolve_private_ipc_dir() / "tray.pid"
        if pid_file.is_file():
            try:
                recorded_pid = int(pid_file.read_text(encoding="utf-8").strip())
                if recorded_pid > 1 and recorded_pid not in (my_pid, exclude_pid):
                    p_cand = psutil.Process(recorded_pid)
                    if self._is_matching_tray_cmdline(p_cand.cmdline()):
                        stale_pids.add(recorded_pid)
            except Exception:
                pass

        for proc in psutil.process_iter(["pid", "cmdline", "status"]):
            try:
                pid = int(proc.info.get("pid") or 0)
                if pid <= 1 or pid in (my_pid, exclude_pid):
                    continue
                if proc.info.get("status") == psutil.STATUS_ZOMBIE:
                    continue
                cmdline = proc.info.get("cmdline") or []
                if self._is_matching_tray_cmdline(cmdline):
                    stale_pids.add(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
                continue

        for pid in sorted(stale_pids):
            try:
                ps_proc = psutil.Process(pid)
                await self._terminate_proc(ps_proc, "stale hyperled-tray", timeout=1.5)
                self.host.logger.info(f"[HyperLED] Terminated stale Desktop Mode tray process PID {pid}")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            except Exception as e:
                self.host.logger.debug(f"[HyperLED] Failed terminating stale tray PID {pid}: {e}")

    async def _start_tray_process_if_needed(self) -> None:
        self._ensure_web_tray_locks()
        async with self._tray_lock:
            if self._shutting_down or not self.config.get("desktop_tray_icon", True):
                return
            if self._is_proc_alive(self.tray_proc):
                return
            if not await self._is_desktop_tray_host_active():
                return
            kwargs = self._get_desktop_session_popen_kwargs(capture_output=True)
            if kwargs is None:
                return
            tray_cmd = self._resolve_tray_command(kwargs["env"])
            if not tray_cmd:
                return
            await self._kill_stale_tray_processes()
            if self._tray_ipc_server is None:
                await self._start_tray_ipc_server()
            try:
                proc = await asyncio.create_subprocess_exec(
                    *tray_cmd,
                    "-s",
                    self._tray_sock_path,
                    **kwargs,
                )
                await self._finish_task(self._tray_log_task)
                self._tray_stopping = False
                self.tray_proc = proc
                if proc.stdout is not None:
                    self._tray_log_task = asyncio.create_task(
                        self._forward_process_logs(proc.stdout, "Tray")
                    )
                self._write_tray_pid_file(proc.pid)
                self.host.logger.info(
                    f"[HyperLED] Started SteamOS Desktop Mode tray icon PID {proc.pid}"
                )
            except Exception as e:
                self.host.logger.warning(f"[HyperLED] Failed starting hyperled-tray: {e}")

    async def _stop_tray_process(self) -> None:
        self._ensure_web_tray_locks()
        async with self._tray_lock:
            proc = self.tray_proc
            self.tray_proc = None
            self._tray_stopping = True
            try:
                if self._is_proc_alive(proc):
                    await self._terminate_proc(proc, "hyperled-tray", timeout=2.0)
                    self.host.logger.info("[HyperLED] Stopped SteamOS Desktop Mode tray icon")
                await self._finish_task(self._tray_log_task)
                self._tray_log_task = None
                await self._kill_stale_tray_processes()
                self._remove_tray_pid_file()
            finally:
                self._tray_stopping = False

    async def _sync_desktop_tray_state(self) -> None:
        """Apply live changes when ``desktop_tray_icon`` is toggled in Decky/Web Settings."""
        await asyncio.to_thread(self._sync_desktop_tray_autostart)
        if self.config.get("desktop_tray_icon", True):
            await self._start_tray_process_if_needed()
        else:
            await self._stop_tray_process()

    async def _tray_monitor_loop(self) -> None:
        """Background watcher starting ``hyperled-tray`` automatically in SteamOS Desktop Mode."""
        try:
            while not self._shutting_down:
                if self.config.get("desktop_tray_icon", True):
                    await self._start_tray_process_if_needed()
                elif self._is_proc_alive(self.tray_proc):
                    await self._stop_tray_process()
                await asyncio.sleep(4.0)
        except asyncio.CancelledError:
            pass

    async def _start_web_and_tray_services(self) -> None:
        self._ensure_web_tray_locks()
        await self._kill_stale_tray_processes()
        await self._start_local_web_server()
        await self._start_tray_ipc_server()
        await asyncio.to_thread(self._sync_desktop_tray_autostart)
        if self._tray_monitor_task is None or self._tray_monitor_task.done():
            self._tray_monitor_task = asyncio.create_task(self._tray_monitor_loop())

    async def _stop_web_and_tray_services(self) -> None:
        if self._tray_monitor_task is not None:
            self._tray_monitor_task.cancel()
            await self._finish_task(self._tray_monitor_task, timeout=1.0)
            self._tray_monitor_task = None
        await self._stop_tray_process()
        await self._stop_tray_ipc_server()
        await self._stop_local_web_server()
