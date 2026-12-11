#!/usr/bin/env python3
"""Lightweight D-Bus StatusNotifierItem system tray helper for HyperLED.

Exports ``org.kde.StatusNotifierItem`` and ``com.canonical.dbusmenu`` over the
session D-Bus using GLib/GIO (``python-gobject``) with no GTK/Qt windowing
dependencies. Communicates with HyperLED's Local Web UI HTTP API
(``http://127.0.0.1:8095``) and falls back to ``hyperled-bridge.sock`` when
only the standalone capture bridge is running.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
"""

DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
  </interface>
</node>
"""


class HyperledClient:
    """Talks to main.py's Local Web UI HTTP API with hyperled-bridge.sock fallback."""

    def __init__(self, base_url: str, bridge_sock: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.bridge_sock = bridge_sock
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _find_bridge_sock(self) -> Path:
        if self.bridge_sock:
            return Path(self.bridge_sock)
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        if runtime:
            cand = Path(runtime) / "hyperled-bridge.sock"
            if cand.exists():
                return cand
        return Path("/tmp/hyperled-bridge.sock")

    def _http_json(self, path: str, payload: Any = None, timeout: float = 2.0) -> dict | None:
        url = f"{self.base_url}{path}"
        data = None
        headers = {}
        method = "GET"
        if payload is not None:
            method = "POST"
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    def _bridge_ctl(self, cmd: str, timeout: float = 2.0) -> str | None:
        sock_path = self._find_bridge_sock()
        if not sock_path.exists():
            return None
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(str(sock_path))
                s.sendall((cmd + "\n").encode("utf-8"))
                return s.recv(1024).decode("utf-8", errors="replace").strip()
        except Exception:
            return None

    def get_status(self) -> dict[str, Any]:
        snap = self._http_json("/api/snapshot")
        if isinstance(snap, dict):
            br = snap.get("bridge") or {}
            return {
                "via": "http",
                "hyperhdr_running": bool(snap.get("running")),
                "bridge_running": bool(br.get("running")),
                "bridge_connected": bool(br.get("connected")),
                "bridge_paused": bool(br.get("paused")),
                "source": str(br.get("source") or ""),
                "monitor": str(br.get("monitor") or ""),
            }

        resp = self._bridge_ctl("STATUS")
        if resp and resp.startswith("OK"):
            kv = {}
            for tok in resp.split()[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kv[k] = v
            return {
                "via": "socket",
                "hyperhdr_running": kv.get("connected") == "1",
                "bridge_running": True,
                "bridge_connected": kv.get("connected") == "1",
                "bridge_paused": kv.get("paused") == "1",
                "source": kv.get("source", ""),
                "monitor": "" if kv.get("monitor") in (None, "-") else kv["monitor"],
            }

        return {
            "via": "offline",
            "hyperhdr_running": False,
            "bridge_running": False,
            "bridge_connected": False,
            "bridge_paused": False,
            "source": "",
            "monitor": "",
        }

    def toggle_pause(self, currently_paused: bool, bridge_running: bool) -> None:
        if bridge_running and not currently_paused:
            if self._http_json("/api/pause_pipe", {}) is None:
                self._bridge_ctl("PAUSE")
        else:
            if self._http_json("/api/start_pipe", {}) is None:
                self._bridge_ctl("RESUME")

    def next_monitor(self) -> None:
        if self._http_json("/api/set_kms_monitor", {"monitor": "next"}) is None:
            self._bridge_ctl("MONITOR next")

    def toggle_hyperhdr(self, running: bool) -> None:
        self._http_json("/api/stop_hyperhdr" if running else "/api/start_hyperhdr", {})


def _open_url(url: str) -> None:
    try:
        subprocess.Popen(
            ["xdg-open", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def run_tray(args: argparse.Namespace) -> int:
    try:
        from gi.repository import Gio, GLib  # type: ignore
    except ImportError:
        sys.stderr.write(
            "Error: python-gobject (gi.repository.Gio/GLib) is required for hyperled-tray.\n"
            "  Arch / CachyOS: sudo pacman -S python-gobject\n"
            "  Fedora / Bazzite: python3-gobject is usually preinstalled.\n"
        )
        return 1

    client = HyperledClient(args.url, args.bridge_sock)
    state: dict[str, Any] = client.get_status()
    revision = [1]
    loop = GLib.MainLoop()

    def status_summary() -> str:
        if state["via"] == "offline":
            return "HyperLED: Offline"
        if not state["bridge_running"]:
            return "HyperLED: Bridge Stopped"
        if state["bridge_paused"]:
            return "HyperLED: Paused"
        src = state["source"] or "idle"
        mon = f" · {state['monitor']}" if state["monitor"] else ""
        return f"HyperLED: Streaming ({src}{mon})" if state["bridge_connected"] else f"HyperLED: Waiting ({src}{mon})"

    def icon_name() -> str:
        if state["bridge_running"] and state["bridge_connected"] and not state["bridge_paused"]:
            return "video-display"
        if state["bridge_paused"]:
            return "media-playback-pause"
        return "preferences-desktop-display"

    def menu_items() -> list[tuple[int, dict[str, Any]]]:
        pause_label = (
            "Pause Capture"
            if (state["bridge_running"] and not state["bridge_paused"])
            else "Resume Capture"
        )
        items: list[tuple[int, dict[str, Any]]] = [
            (1, {"label": GLib.Variant("s", status_summary()), "enabled": GLib.Variant("b", False)}),
            (2, {"type": GLib.Variant("s", "separator")}),
            (3, {"label": GLib.Variant("s", pause_label), "enabled": GLib.Variant("b", True)}),
            (4, {"label": GLib.Variant("s", "Switch Monitor (Next)"), "enabled": GLib.Variant("b", True)}),
            (5, {"type": GLib.Variant("s", "separator")}),
            (6, {"label": GLib.Variant("s", "Open HyperLED Web UI"), "enabled": GLib.Variant("b", True)}),
            (7, {"label": GLib.Variant("s", "Open HyperHDR LED Setup"), "enabled": GLib.Variant("b", True)}),
        ]
        if state["via"] == "http":
            hdr_label = "Stop HyperHDR" if state["hyperhdr_running"] else "Start HyperHDR"
            items.append((8, {"label": GLib.Variant("s", hdr_label), "enabled": GLib.Variant("b", True)}))
        items.extend([
            (9, {"type": GLib.Variant("s", "separator")}),
            (10, {"label": GLib.Variant("s", "Quit Tray"), "enabled": GLib.Variant("b", True)}),
        ])
        return items

    def build_layout() -> GLib.Variant:
        children = [
            GLib.Variant("(ia{sv}av)", (item_id, props, []))
            for item_id, props in menu_items()
        ]
        return GLib.Variant("(ia{sv}av)", (0, {}, children))

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    sni_info = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
    menu_info = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_XML)

    def emit_updates() -> None:
        revision[0] += 1
        try:
            bus.emit_signal(None, "/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewIcon", None)
            bus.emit_signal(None, "/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewToolTip", None)
            bus.emit_signal(
                None,
                "/MenuBar",
                "com.canonical.dbusmenu",
                "LayoutUpdated",
                GLib.Variant("(ui)", (revision[0], 0)),
            )
        except Exception:
            pass

    def refresh_async() -> None:
        def _worker():
            new_state = client.get_status()
            if new_state != state:
                state.clear()
                state.update(new_state)
                GLib.idle_add(emit_updates)
        threading.Thread(target=_worker, daemon=True).start()

    def on_sni_method(_conn, _sender, _path, _iface, method, _params, inv):
        if method == "Activate":
            _open_url(args.url)
        elif method == "SecondaryActivate":
            threading.Thread(
                target=lambda: (client.toggle_pause(state["bridge_paused"], state["bridge_running"]), refresh_async()),
                daemon=True,
            ).start()
        inv.return_value(None)

    def on_sni_prop(_conn, _sender, _path, _iface, prop):
        if prop == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop == "Id":
            return GLib.Variant("s", "hyperled-tray")
        if prop == "Title":
            return GLib.Variant("s", "HyperLED")
        if prop == "Status":
            return GLib.Variant("s", "Active")
        if prop == "WindowId":
            return GLib.Variant("i", 0)
        if prop == "IconName":
            return GLib.Variant("s", icon_name())
        if prop == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop == "Menu":
            return GLib.Variant("o", "/MenuBar")
        if prop == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", (icon_name(), [], "HyperLED", status_summary()))
        return None

    def on_menu_method(_conn, _sender, _path, _iface, method, params, inv):
        if method == "GetLayout":
            inv.return_value(GLib.Variant("(u(ia{sv}av))", (revision[0], build_layout().unpack())))
            return
        if method == "GetGroupProperties":
            ids = set(params.unpack()[0])
            res = [(i, p) for i, p in menu_items() if not ids or i in ids]
            inv.return_value(GLib.Variant("(a(ia{sv}))", (res,)))
            return
        if method == "AboutToShow":
            refresh_async()
            inv.return_value(GLib.Variant("(b)", (True,)))
            return
        if method == "Event":
            item_id, event_id = params.unpack()[0], params.unpack()[1]
            if event_id == "clicked":
                if item_id == 3:
                    threading.Thread(
                        target=lambda: (client.toggle_pause(state["bridge_paused"], state["bridge_running"]), refresh_async()),
                        daemon=True,
                    ).start()
                elif item_id == 4:
                    threading.Thread(
                        target=lambda: (client.next_monitor(), refresh_async()),
                        daemon=True,
                    ).start()
                elif item_id == 6:
                    _open_url(args.url)
                elif item_id == 7:
                    _open_url(f"{args.url.rstrip('/')}/hyperhdr/#conf_leds")
                elif item_id == 8:
                    threading.Thread(
                        target=lambda: (client.toggle_hyperhdr(state["hyperhdr_running"]), refresh_async()),
                        daemon=True,
                    ).start()
                elif item_id == 10:
                    loop.quit()
            inv.return_value(None)
            return
        inv.return_value(None)

    def on_menu_prop(_conn, _sender, _path, _iface, prop):
        if prop == "Version":
            return GLib.Variant("u", 3)
        if prop == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop == "Status":
            return GLib.Variant("s", "normal")
        return None

    bus.register_object(
        "/StatusNotifierItem",
        sni_info.interfaces[0],
        on_sni_method,
        on_sni_prop,
        None,
    )
    bus.register_object(
        "/MenuBar",
        menu_info.interfaces[0],
        on_menu_method,
        on_menu_prop,
        None,
    )

    bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
    Gio.bus_own_name_on_connection(bus, bus_name, Gio.BusNameOwnerFlags.NONE, None, None)

    try:
        bus.call_sync(
            "org.kde.StatusNotifierWatcher",
            "/StatusNotifierWatcher",
            "org.kde.StatusNotifierWatcher",
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (bus_name,)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
    except Exception as e:
        sys.stderr.write(f"[hyperled-tray] StatusNotifierWatcher registration note: {e}\n")

    GLib.timeout_add_seconds(5, lambda: (refresh_async(), True)[1])
    signal.signal(signal.SIGINT, lambda *_: loop.quit())
    signal.signal(signal.SIGTERM, lambda *_: loop.quit())
    loop.run()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hyperled-tray",
        description="System tray icon for HyperLED (StatusNotifierItem over session D-Bus).",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("HYPERLED_WEB_URL", "http://127.0.0.1:8095"),
        help="HyperLED Local Web UI base URL (default: http://127.0.0.1:8095)",
    )
    parser.add_argument(
        "--bridge-sock",
        default=os.environ.get("FLATBUF_CTL_SOCK"),
        help="Optional override path to hyperled-bridge.sock for direct fallback",
    )
    return run_tray(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
