"""Lightweight stdlib asyncio HTTP/SSE server and HyperHDR reverse proxy.

Serves the HyperLED Local Web UI (``web/``), dispatches ``POST /api/<method>``
calls to the running ``Plugin`` instance, streams real-time status updates over
``GET /api/events`` (Server-Sent Events), and reverse-proxies ``/hyperhdr/*``
(both HTTP and WebSocket) to HyperHDR's web interface on port 8090.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import decky

from .decky_shim import register_event_listener, unregister_event_listener

_ALLOWED_RPC_METHODS = frozenset(
    {
        "status_running",
        "start_hyperhdr",
        "stop_hyperhdr",
        "status_pipe",
        "start_pipe",
        "pause_pipe",
        "quit_pipe",
        "get_bridge_status",
        "get_cpu_usage",
        "get_desktop_capture_info",
        "get_background_effect_status",
        "get_config",
        "set_config",
        "get_kms_monitors",
        "set_kms_monitor",
        "list_game_profiles",
        "apply_game_profile",
        "get_available_effects",
        "set_background_effect",
    }
)

_EMBEDDED_INJECT = (
    '<base href="/hyperhdr/">'
    "<style id=\"hyperled-embedded-css\">"
    "body.hyperled-embedded #main-window-aside,"
    "body.hyperled-embedded .main-header,"
    "body.hyperled-embedded .main-footer,"
    "body.hyperled-embedded #sidebar-overlay { display: none !important; }"
    "body.hyperled-embedded .content-wrapper { margin-left: 0 !important; min-height: 100vh !important; }"
    "</style>"
    "<script>"
    "if (location.search.indexOf('embedded=1') !== -1) {"
    "  document.addEventListener('DOMContentLoaded', function() {"
    "    document.body.classList.add('hyperled-embedded');"
    "  });"
    "}"
    "</script>"
)

_BASE_HREF_INJECT = '<base href="/hyperhdr/">'

_HYPERHDR_OFFLINE_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HyperHDR Offline</title>
<style>
body{margin:0;background:#11141a;color:#e5e7eb;font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;text-align:center}
.box{max-width:420px;padding:24px;border-radius:12px;background:#1a1f29;border:1px solid #2b3240}
h2{margin:0 0 8px;font-size:18px}p{margin:0;color:#9ca3af;font-size:14px;line-height:1.5}
</style></head><body><div class="box"><h2>HyperHDR is not running</h2>
<p>Start HyperHDR from the Dashboard tab (or wait a moment if it is starting up), then reload this tab.</p>
</div></body></html>
""".encode("utf-8")


class HyperledWebServer:
    """Asyncio HTTP/1.1 + SSE + HyperHDR reverse-proxy server."""

    def __init__(self, plugin: Any, host: str = "127.0.0.1", port: int = 8095):
        self.plugin = plugin
        self.host = host
        self.port = int(port)
        self.web_dir = self._resolve_web_dir()
        self._server: asyncio.AbstractServer | None = None
        self._sse_queues: set[asyncio.Queue] = set()
        self._listener_registered = False

    def _resolve_web_dir(self) -> Path:
        candidates = [
            self.plugin.plugin_dir / "web",
            Path(__file__).resolve().parents[2] / "web",
            Path("/usr/share/hyperled/web"),
        ]
        for cand in candidates:
            if cand.is_dir():
                return cand
        return candidates[0]

    def _on_event(self, event: str, payload: Any) -> None:
        item = (event, payload)
        for q in list(self._sse_queues):
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(item)
                except Exception:
                    pass

    async def start(self) -> None:
        if self._server is not None:
            return
        try:
            self._server = await asyncio.start_server(
                self._handle_client, self.host, self.port
            )
            register_event_listener(self._on_event)
            self._listener_registered = True
            decky.logger.info(
                f"[HyperLED] Local Web UI listening on http://{self.host}:{self.port}"
            )
        except OSError as e:
            decky.logger.warning(
                f"[HyperLED] Could not start Local Web UI on {self.host}:{self.port}: {e}"
            )
            self._server = None

    async def stop(self) -> None:
        if self._listener_registered:
            unregister_event_listener(self._on_event)
            self._listener_registered = False
        for q in list(self._sse_queues):
            try:
                q.put_nowait(None)
            except Exception:
                pass
        self._sse_queues.clear()
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=2.0)
            except Exception:
                pass
            self._server = None

    # ---------------------------------------------------
    # HTTP parsing & response helpers
    # ---------------------------------------------------

    @staticmethod
    async def _read_http_request(
        reader: asyncio.StreamReader,
    ) -> tuple[str, str, str, dict[str, str], bytes] | None:
        try:
            header_bytes = await asyncio.wait_for(
                reader.readuntil(b"\r\n\r\n"), timeout=10.0
            )
        except Exception:
            return None
        lines = header_bytes.decode("latin-1", errors="replace").split("\r\n")
        if not lines or not lines[0]:
            return None
        parts = lines[0].split(" ", 2)
        if len(parts) < 2:
            return None
        method = parts[0].upper()
        target = parts[1]
        version = parts[2] if len(parts) == 3 else "HTTP/1.1"
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        body = b""
        content_len = int(headers.get("content-length", "0") or "0")
        if content_len > 0:
            if content_len > 4 * 1024 * 1024:
                return None
            body = await asyncio.wait_for(reader.readexactly(content_len), timeout=15.0)
        return method, target, version, headers, body

    @staticmethod
    async def _send_response(
        writer: asyncio.StreamWriter,
        status: int,
        reason: str,
        body: bytes,
        content_type: str = "application/json; charset=utf-8",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        hdrs = [
            f"HTTP/1.1 {status} {reason}",
            f"Content-Type: {content_type}",
            f"Content-Length: {len(body)}",
            "Cache-Control: no-store",
            "Connection: close",
        ]
        if extra_headers:
            for k, v in extra_headers.items():
                hdrs.append(f"{k}: {v}")
        raw = ("\r\n".join(hdrs) + "\r\n\r\n").encode("latin-1") + body
        writer.write(raw)
        await writer.drain()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            req = await self._read_http_request(reader)
            if req is None:
                return
            method, target, version, headers, body = req
            parsed = urlsplit(target)
            path = parsed.path

            if path == "/hyperhdr" or path.startswith("/hyperhdr/"):
                await self._handle_hyperhdr_proxy(
                    reader, writer, method, target, version, headers, body
                )
                return

            if path == "/api/events" and method == "GET":
                await self._handle_sse(writer)
                return

            if path == "/api/snapshot" and method == "GET":
                await self._handle_snapshot(writer)
                return

            if path.startswith("/api/") and method in ("POST", "GET"):
                await self._handle_api(writer, path[5:], body)
                return

            if method == "GET":
                await self._handle_static(writer, path)
                return

            await self._send_response(
                writer, 405, "Method Not Allowed", b'{"error":"method not allowed"}'
            )
        except Exception as e:
            decky.logger.debug(f"[HyperLED] Web server request error: {e}")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    # ---------------------------------------------------
    # API & SSE endpoints
    # ---------------------------------------------------

    async def _handle_snapshot(self, writer: asyncio.StreamWriter) -> None:
        p = self.plugin
        running = await p.status_running()
        bridge = await p.get_bridge_status()
        bg_effect = await p.get_background_effect_status()
        config = await p.get_config()
        monitors = await p.get_kms_monitors()
        desktop_info = await p.get_desktop_capture_info()
        try:
            profiles = await p.list_game_profiles()
        except Exception:
            profiles = []
        payload = {
            "running": bool(running),
            "bridge": bridge,
            "bg_effect": bg_effect,
            "config": config,
            "monitors": monitors,
            "profiles": profiles,
            "desktop_info": desktop_info,
            "standalone": bool(getattr(decky, "DECKY_STANDALONE", False)),
            "version": str(getattr(decky, "DECKY_PLUGIN_VERSION", "unknown")),
        }
        await self._send_response(
            writer, 200, "OK", json.dumps(payload).encode("utf-8")
        )

    async def _handle_api(
        self, writer: asyncio.StreamWriter, method_name: str, body: bytes
    ) -> None:
        if method_name not in _ALLOWED_RPC_METHODS:
            await self._send_response(
                writer,
                404,
                "Not Found",
                json.dumps({"error": f"Unknown method: {method_name}"}).encode("utf-8"),
            )
            return

        fn = getattr(self.plugin, method_name, None)
        if fn is None or not callable(fn):
            await self._send_response(
                writer,
                404,
                "Not Found",
                json.dumps({"error": f"Unavailable method: {method_name}"}).encode("utf-8"),
            )
            return

        args: list[Any] = []
        kwargs: dict[str, Any] = {}
        if body:
            try:
                parsed = json.loads(body.decode("utf-8"))
                if isinstance(parsed, dict):
                    if "args" in parsed or "kwargs" in parsed:
                        args = list(parsed.get("args") or [])
                        kwargs = dict(parsed.get("kwargs") or {})
                    elif method_name == "set_config":
                        args = [parsed]
                    else:
                        kwargs = parsed
                elif isinstance(parsed, list):
                    args = parsed
            except Exception as e:
                await self._send_response(
                    writer,
                    400,
                    "Bad Request",
                    json.dumps({"error": f"Invalid JSON: {e}"}).encode("utf-8"),
                )
                return

        try:
            result = fn(*args, **kwargs)
            if asyncio.iscoroutine(result):
                result = await result
            await self._send_response(
                writer,
                200,
                "OK",
                json.dumps({"ok": True, "result": result}).encode("utf-8"),
            )
        except Exception as e:
            await self._send_response(
                writer,
                500,
                "Internal Server Error",
                json.dumps({"ok": False, "error": str(e)}).encode("utf-8"),
            )

    async def _handle_sse(self, writer: asyncio.StreamWriter) -> None:
        hdr = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/event-stream\r\n"
            "Cache-Control: no-cache\r\n"
            "Connection: keep-alive\r\n\r\n"
        ).encode("latin-1")
        writer.write(hdr)
        await writer.drain()

        q: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._sse_queues.add(q)
        try:
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=25.0)
                except asyncio.TimeoutError:
                    writer.write(b": keepalive\n\n")
                    await writer.drain()
                    continue
                if item is None:
                    break
                event_name, payload = item
                msg = (
                    f"event: {event_name}\n"
                    f"data: {json.dumps(payload)}\n\n"
                ).encode("utf-8")
                writer.write(msg)
                await writer.drain()
        except Exception:
            pass
        finally:
            self._sse_queues.discard(q)

    # ---------------------------------------------------
    # Static file serving
    # ---------------------------------------------------

    async def _handle_static(self, writer: asyncio.StreamWriter, path: str) -> None:
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        try:
            target = (self.web_dir / rel).resolve()
            web_root = self.web_dir.resolve()
            if not str(target).startswith(str(web_root)) or not target.is_file():
                await self._send_response(
                    writer,
                    404,
                    "Not Found",
                    b"Not Found",
                    content_type="text/plain; charset=utf-8",
                )
                return
            ctype, _ = mimetypes.guess_type(str(target))
            if not ctype:
                ctype = "application/octet-stream"
            elif ctype.startswith("text/") or ctype in (
                "application/javascript",
                "application/json",
            ):
                ctype = f"{ctype}; charset=utf-8"
            await self._send_response(
                writer, 200, "OK", target.read_bytes(), content_type=ctype
            )
        except Exception as e:
            await self._send_response(
                writer,
                500,
                "Internal Server Error",
                str(e).encode("utf-8"),
                content_type="text/plain; charset=utf-8",
            )

    # ---------------------------------------------------
    # HyperHDR Reverse Proxy (HTTP + WebSocket)
    # ---------------------------------------------------

    def _get_hyperhdr_web_target(self) -> tuple[str, int]:
        raw_host = str(self.plugin.config.get("host", "127.0.0.1") or "127.0.0.1").strip()
        if raw_host in ("", "localhost", "::1"):
            raw_host = "127.0.0.1"
        return raw_host, 8090

    @staticmethod
    async def _pipe_stream(
        src: asyncio.StreamReader, dst: asyncio.StreamWriter
    ) -> None:
        try:
            while True:
                chunk = await src.read(16384)
                if not chunk:
                    break
                dst.write(chunk)
                await dst.drain()
        except Exception:
            pass
        finally:
            try:
                if dst.can_write_eof():
                    dst.write_eof()
            except Exception:
                pass

    async def _handle_hyperhdr_proxy(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        method: str,
        target: str,
        version: str,
        headers: dict[str, str],
        body: bytes,
    ) -> None:
        if target == "/hyperhdr":
            await self._send_response(
                client_writer,
                302,
                "Found",
                b"",
                content_type="text/plain",
                extra_headers={"Location": "/hyperhdr/"},
            )
            return

        up_target = target[len("/hyperhdr") :]
        if not up_target or not up_target.startswith("/"):
            up_target = "/" + up_target

        up_host, up_port = self._get_hyperhdr_web_target()
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(up_host, up_port), timeout=3.0
            )
        except Exception:
            await self._send_response(
                client_writer,
                503,
                "Service Unavailable",
                _HYPERHDR_OFFLINE_HTML,
                content_type="text/html; charset=utf-8",
            )
            return

        is_ws = headers.get("upgrade", "").lower() == "websocket"
        try:
            fwd_lines = [f"{method} {up_target} {version}"]
            for k, v in headers.items():
                if k == "host":
                    fwd_lines.append(f"Host: {up_host}:{up_port}")
                elif k == "accept-encoding" and not is_ws:
                    # Request uncompressed HTML so embedded CSS injection works cleanly.
                    fwd_lines.append("Accept-Encoding: identity")
                elif k == "connection" and not is_ws:
                    fwd_lines.append("Connection: close")
                else:
                    fwd_lines.append(f"{k}: {v}")
            if not is_ws and "connection" not in headers:
                fwd_lines.append("Connection: close")
            up_writer.write(("\r\n".join(fwd_lines) + "\r\n\r\n").encode("latin-1") + body)
            await up_writer.drain()

            if is_ws:
                await asyncio.gather(
                    self._pipe_stream(client_reader, up_writer),
                    self._pipe_stream(up_reader, client_writer),
                    return_exceptions=True,
                )
                return

            resp_hdr_bytes = await asyncio.wait_for(
                up_reader.readuntil(b"\r\n\r\n"), timeout=10.0
            )
            resp_lines = resp_hdr_bytes.decode("latin-1", errors="replace").split("\r\n")
            status_line = resp_lines[0]
            resp_headers: list[tuple[str, str]] = []
            ctype = ""
            content_len: int | None = None
            is_chunked = False
            for line in resp_lines[1:]:
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                kl = k.strip().lower()
                vs = v.strip()
                if kl == "content-type":
                    ctype = vs.lower()
                elif kl == "content-length":
                    try:
                        content_len = int(vs)
                    except ValueError:
                        pass
                elif kl == "transfer-encoding" and "chunked" in vs.lower():
                    is_chunked = True
                resp_headers.append((k.strip(), vs))

            if is_chunked:
                resp_body = await self._read_chunked(up_reader)
            elif content_len is not None:
                resp_body = await asyncio.wait_for(
                    up_reader.readexactly(content_len), timeout=15.0
                )
            else:
                resp_body = await asyncio.wait_for(up_reader.read(), timeout=15.0)

            parsed = urlsplit(up_target)
            if "text/html" in ctype and parsed.path in ("/", "/index.html"):
                qs = parse_qs(parsed.query)
                embedded = qs.get("embedded", ["0"])[0] == "1"
                inject = _EMBEDDED_INJECT if embedded else _BASE_HREF_INJECT
                html = resp_body.decode("utf-8", errors="replace")
                if "</head>" in html:
                    html = html.replace("</head>", inject + "</head>", 1)
                else:
                    html = inject + html
                resp_body = html.encode("utf-8")

            out_lines = [status_line]
            for k, v in resp_headers:
                kl = k.lower()
                if kl in ("content-length", "transfer-encoding", "connection"):
                    continue
                if kl == "location" and v.startswith("/"):
                    v = "/hyperhdr" + v
                out_lines.append(f"{k}: {v}")
            out_lines.append(f"Content-Length: {len(resp_body)}")
            out_lines.append("Connection: close")
            client_writer.write(
                ("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1") + resp_body
            )
            await client_writer.drain()
        except Exception as e:
            decky.logger.debug(f"[HyperLED] HyperHDR proxy error for {up_target}: {e}")
        finally:
            try:
                up_writer.close()
                await up_writer.wait_closed()
            except Exception:
                pass

    @staticmethod
    async def _read_chunked(reader: asyncio.StreamReader) -> bytes:
        chunks = bytearray()
        while True:
            size_line = await asyncio.wait_for(reader.readline(), timeout=10.0)
            if not size_line:
                break
            size_str = size_line.split(b";", 1)[0].strip()
            if not size_str:
                continue
            size = int(size_str, 16)
            if size == 0:
                await reader.readline()
                break
            chunks.extend(await asyncio.wait_for(reader.readexactly(size), timeout=15.0))
            await reader.readexactly(2)  # trailing CRLF
        return bytes(chunks)
