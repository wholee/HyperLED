#!/usr/bin/env python3
"""Zero-dependency ``sd-bus`` StatusNotifierItem & DBusMenu tray daemon for HyperLED.

Runs as the unprivileged desktop user against the session D-Bus using Python's
standard library + ``ctypes`` bindings to ``libsystemd.so.0`` (no ``python-gobject``,
GTK, or Qt dependencies, and no architecture-specific vtable struct bitfields).

Features:
- Atomic single-instance ownership of ``org.hyperled.Tray``
  (``SD_BUS_NAME_ALLOW_REPLACEMENT | SD_BUS_NAME_REPLACE_EXISTING``) with
  immediate exit on ``NameLost``, preventing duplicate tray icons across
  ``builddeploy`` reloads or concurrent launchers.
- Dynamic 24x24 ARGB32 ``IconPixmap`` reflecting live HyperHDR & screen-capture state.
- ``com.canonical.dbusmenu`` tree with dedicated **Profile** and **Monitor**
  select submenus (radio items) plus authenticated Local Web UI & LED Hardware
  launchers over ``$XDG_RUNTIME_DIR/hyperled/tray.sock``.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import select
import signal
import socket
import sys
import time
from typing import Any

SINGLETON_BUS_NAME = "org.hyperled.Tray"
WATCHER_BUS_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_OBJ_PATH = "/StatusNotifierWatcher"
WATCHER_IFACE = "org.kde.StatusNotifierWatcher"

SNI_OBJ_PATH = "/StatusNotifierItem"
SNI_IFACE = "org.kde.StatusNotifierItem"

MENU_OBJ_PATH = "/MenuBar"
MENU_IFACE = "com.canonical.dbusmenu"

DBUS_PROPS_IFACE = "org.freedesktop.DBus.Properties"
DBUS_INTROSPECT_IFACE = "org.freedesktop.DBus.Introspectable"

SD_BUS_NAME_ALLOW_REPLACEMENT = 1 << 0
SD_BUS_NAME_REPLACE_EXISTING = 1 << 1

ID_ROOT = 0
ID_STATUS = 1
ID_SEP_TOP = 2
ID_TOGGLE_HDR = 3
ID_TOGGLE_PIPE = 4
ID_PROFILE_SUBMENU = 5
ID_MONITOR_SUBMENU = 6
ID_SEP_WEB = 7
ID_OPEN_WEB_PROFILE = 8
ID_OPEN_WEB_HARDWARE = 9

ID_PROFILE_AUTO = 998
ID_PROFILE_SEP = 999
ID_PROFILE_BASE = 1000
ID_MONITOR_POLICY_BASE = 2000
ID_MONITOR_SEP = 2099
ID_MONITOR_DETECTED_BASE = 2100

SNI_INTROSPECT_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
"""

MENU_INTROSPECT_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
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
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
  </interface>
</node>
"""


class SdBusError(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char_p),
        ("message", ctypes.c_char_p),
        ("_need_free", ctypes.c_int),
    ]


MSG_HANDLER_FN = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(SdBusError),
)


def _load_sdbus() -> ctypes.CDLL:
    lib = ctypes.CDLL("libsystemd.so.0")

    lib.sd_bus_open_user.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    lib.sd_bus_open_user.restype = ctypes.c_int

    lib.sd_bus_close.argtypes = [ctypes.c_void_p]
    lib.sd_bus_close.restype = None

    lib.sd_bus_flush.argtypes = [ctypes.c_void_p]
    lib.sd_bus_flush.restype = ctypes.c_int

    lib.sd_bus_unref.argtypes = [ctypes.c_void_p]
    lib.sd_bus_unref.restype = ctypes.c_void_p

    lib.sd_bus_slot_unref.argtypes = [ctypes.c_void_p]
    lib.sd_bus_slot_unref.restype = ctypes.c_void_p

    lib.sd_bus_request_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint64]
    lib.sd_bus_request_name.restype = ctypes.c_int

    lib.sd_bus_release_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.sd_bus_release_name.restype = ctypes.c_int

    lib.sd_bus_add_object.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_char_p,
        MSG_HANDLER_FN,
        ctypes.c_void_p,
    ]
    lib.sd_bus_add_object.restype = ctypes.c_int

    lib.sd_bus_add_match.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_char_p,
        MSG_HANDLER_FN,
        ctypes.c_void_p,
    ]
    lib.sd_bus_add_match.restype = ctypes.c_int

    lib.sd_bus_process.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.sd_bus_process.restype = ctypes.c_int

    lib.sd_bus_get_fd.argtypes = [ctypes.c_void_p]
    lib.sd_bus_get_fd.restype = ctypes.c_int

    lib.sd_bus_get_events.argtypes = [ctypes.c_void_p]
    lib.sd_bus_get_events.restype = ctypes.c_int

    lib.sd_bus_send.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint64),
    ]
    lib.sd_bus_send.restype = ctypes.c_int

    lib.sd_bus_call.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint64,
        ctypes.POINTER(SdBusError),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.sd_bus_call.restype = ctypes.c_int

    lib.sd_bus_error_free.argtypes = [ctypes.POINTER(SdBusError)]
    lib.sd_bus_error_free.restype = None

    lib.sd_bus_message_unref.argtypes = [ctypes.c_void_p]
    lib.sd_bus_message_unref.restype = ctypes.c_void_p

    lib.sd_bus_message_get_path.argtypes = [ctypes.c_void_p]
    lib.sd_bus_message_get_path.restype = ctypes.c_char_p

    lib.sd_bus_message_get_interface.argtypes = [ctypes.c_void_p]
    lib.sd_bus_message_get_interface.restype = ctypes.c_char_p

    lib.sd_bus_message_get_member.argtypes = [ctypes.c_void_p]
    lib.sd_bus_message_get_member.restype = ctypes.c_char_p

    lib.sd_bus_message_new_method_call.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
    ]
    lib.sd_bus_message_new_method_call.restype = ctypes.c_int

    lib.sd_bus_message_new_method_return.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.sd_bus_message_new_method_return.restype = ctypes.c_int

    lib.sd_bus_message_new_signal.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
    ]
    lib.sd_bus_message_new_signal.restype = ctypes.c_int

    lib.sd_bus_message_append_basic.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char,
        ctypes.c_void_p,
    ]
    lib.sd_bus_message_append_basic.restype = ctypes.c_int

    lib.sd_bus_message_append_array.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    lib.sd_bus_message_append_array.restype = ctypes.c_int

    lib.sd_bus_message_open_container.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char,
        ctypes.c_char_p,
    ]
    lib.sd_bus_message_open_container.restype = ctypes.c_int

    lib.sd_bus_message_close_container.argtypes = [ctypes.c_void_p]
    lib.sd_bus_message_close_container.restype = ctypes.c_int

    lib.sd_bus_message_enter_container.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char,
        ctypes.c_char_p,
    ]
    lib.sd_bus_message_enter_container.restype = ctypes.c_int

    lib.sd_bus_message_exit_container.argtypes = [ctypes.c_void_p]
    lib.sd_bus_message_exit_container.restype = ctypes.c_int

    lib.sd_bus_message_read_basic.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char,
        ctypes.c_void_p,
    ]
    lib.sd_bus_message_read_basic.restype = ctypes.c_int

    lib.sd_bus_message_skip.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.sd_bus_message_skip.restype = ctypes.c_int

    return lib


def build_icon_pixmap_24(online: bool, hyperhdr: bool, pipe: bool) -> bytes:
    """Render a 24x24 ARGB32 (big-endian ``[A, R, G, B]``) monitor + ambilight icon."""
    buf = bytearray(24 * 24 * 4)

    for y in range(24):
        for x in range(24):
            off = (y * 24 + x) * 4
            a = r = g = b = 0

            # Monitor stand neck & base
            if y == 20 and 10 <= x <= 13:
                a, r, g, b = 0xEB, 0x8C, 0x9E, 0xB0
            elif y == 21 and 7 <= x <= 16:
                a, r, g, b = 0xF5, 0xA0, 0xB2, 0xC4
            elif 2 <= x <= 21 and 3 <= y <= 18:
                # Rounded outer corners
                is_corner = (x in (2, 21)) and (y in (3, 18))
                if not is_corner:
                    if 4 <= x <= 19 and 5 <= y <= 16:
                        # Inner display panel + center status badge
                        if 10 <= x <= 13 and 9 <= y <= 12:
                            if not online or not hyperhdr:
                                a, r, g, b = 0xF8, 0x6E, 0x80, 0x91
                            elif pipe:
                                a, r, g, b = 0xFF, 0x4C, 0xD9, 0x64
                            else:
                                a, r, g, b = 0xFF, 0xFF, 0xB7, 0x4D
                        else:
                            a, r, g, b = 0xF8, 0x10, 0x17, 0x20
                    else:
                        # Ambilight perimeter LED bezel
                        if online and hyperhdr:
                            if y <= 4:
                                a, r, g, b = 0xFF, 0x1A, 0xAF, 0xFF
                            elif y >= 17:
                                a, r, g, b = 0xFF, 0xFF, 0xA7, 0x26
                            elif x <= 3:
                                a, r, g, b = 0xFF, 0x4C, 0xCD, 0x6E
                            else:
                                a, r, g, b = 0xFF, 0xC4, 0x5C, 0xFF
                        else:
                            a, r, g, b = 0xFF, 0x68, 0x7C, 0x90

            buf[off] = a
            buf[off + 1] = r
            buf[off + 2] = g
            buf[off + 3] = b

    return bytes(buf)


def _default_tray_sock_path() -> str:
    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if xdg.startswith("/"):
        return f"{xdg}/hyperled/tray.sock"
    return f"/tmp/hyperled-{os.getuid()}/tray.sock"


class TrayIpcClient:
    """Line-oriented UNIX domain socket client for ``tray.sock``."""

    def __init__(self, sock_path: str) -> None:
        self.sock_path = sock_path

    def request(self, cmd: str, timeout: float = 2.5) -> str | None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(self.sock_path)
            s.sendall((cmd.strip() + "\n").encode("utf-8"))
            chunks: list[bytes] = []
            total = 0
            while total < 65536:
                data = s.recv(4096)
                if not data:
                    break
                chunks.append(data)
                total += len(data)
                if b"\n" in data:
                    break
            return b"".join(chunks).decode("utf-8", errors="replace").strip()
        except OSError:
            return None
        finally:
            try:
                s.close()
            except OSError:
                pass


def _watcher_has_owner(lib: ctypes.CDLL, bus: ctypes.c_void_p) -> bool:
    call_msg = ctypes.c_void_p()
    rc = lib.sd_bus_message_new_method_call(
        bus,
        ctypes.byref(call_msg),
        b"org.freedesktop.DBus",
        b"/org/freedesktop/DBus",
        b"org.freedesktop.DBus",
        b"NameHasOwner",
    )
    if rc < 0 or not call_msg.value:
        return False

    reply_msg = ctypes.c_void_p()
    err = SdBusError(None, None, 0)
    try:
        name_b = ctypes.c_char_p(WATCHER_BUS_NAME.encode("utf-8"))
        if lib.sd_bus_message_append_basic(call_msg, b"s", name_b) < 0:
            return False
        rc = lib.sd_bus_call(
            bus,
            call_msg,
            2_000_000,
            ctypes.byref(err),
            ctypes.byref(reply_msg),
        )
        if rc < 0 or not reply_msg.value:
            return False
        owned = ctypes.c_int(0)
        if lib.sd_bus_message_read_basic(reply_msg, b"b", ctypes.byref(owned)) < 0:
            return False
        return bool(owned.value)
    finally:
        if reply_msg.value:
            lib.sd_bus_message_unref(reply_msg)
        lib.sd_bus_message_unref(call_msg)
        lib.sd_bus_error_free(ctypes.byref(err))


def probe_watcher_only() -> int:
    try:
        lib = _load_sdbus()
    except OSError as e:
        sys.stderr.write(f"hyperled-tray: failed loading libsystemd.so.0: {e}\n")
        return 1
    bus = ctypes.c_void_p()
    rc = lib.sd_bus_open_user(ctypes.byref(bus))
    if rc < 0 or not bus.value:
        return 1
    try:
        return 0 if _watcher_has_owner(lib, bus) else 1
    finally:
        lib.sd_bus_unref(bus)


class HyperledTrayDaemon:
    """D-Bus StatusNotifierItem and ``com.canonical.dbusmenu`` controller."""

    def __init__(self, lib: ctypes.CDLL, bus: ctypes.c_void_p, sock_path: str) -> None:
        self.lib = lib
        self.bus = bus
        self.ipc = TrayIpcClient(sock_path)
        self.sni_bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.running = True
        self.revision = 1

        self.state: dict[str, Any] = self._empty_state()
        self.icon_bytes: bytes = build_icon_pixmap_24(False, False, False)
        self._menu_tree: dict[str, Any] = {}
        self._nodes_by_id: dict[int, dict[str, Any]] = {}
        self._click_actions: dict[int, tuple[str, str]] = {}
        self._rebuild_menu_model()

        # Keep strong references to ctypes callbacks for the life of the daemon
        self._sni_cb = MSG_HANDLER_FN(self._on_sni_message)
        self._menu_cb = MSG_HANDLER_FN(self._on_menu_message)
        self._lost_cb = MSG_HANDLER_FN(self._on_name_lost_signal)
        self._watcher_cb = MSG_HANDLER_FN(self._on_watcher_owner_changed)

        self._slots: list[ctypes.c_void_p] = []

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "online": False,
            "hyperhdr": False,
            "pipe": False,
            "paused": False,
            "active_profile": "default",
            "active_profile_name": "Global profile",
            "profile_mode": "auto",
            "auto_match_reason": "",
            "profiles": [{"id": "default", "name": "Global profile"}],
            "selected_monitor": "auto",
            "live_monitor": "",
            "monitor_summary": "Auto",
            "monitor_policies": [
                {"id": "auto", "label": "Auto (Prefer External)"},
                {"id": "external", "label": "External Display"},
            ],
            "detected_monitors": [],
        }

    def refresh_status(self) -> bool:
        """Query ``STATUS_JSON`` over ``tray.sock`` and return True if tray state changed."""
        prev = self.state
        reply = self.ipc.request("STATUS_JSON")
        next_state: dict[str, Any] | None = None

        if reply and reply.startswith("OK\t"):
            try:
                parsed = json.loads(reply[3:])
                if isinstance(parsed, dict):
                    profs = parsed.get("profiles")
                    if not isinstance(profs, list) or not profs:
                        profs = [{"id": "default", "name": "Global profile"}]
                    policies = parsed.get("monitor_policies")
                    if not isinstance(policies, list) or not policies:
                        policies = [
                            {"id": "auto", "label": "Auto (Prefer External)"},
                            {"id": "external", "label": "External Display"},
                        ]
                    detected = parsed.get("detected_monitors")
                    if not isinstance(detected, list):
                        detected = []
                    next_state = {
                        "online": True,
                        "hyperhdr": bool(parsed.get("hyperhdr")),
                        "pipe": bool(parsed.get("pipe")),
                        "paused": bool(parsed.get("paused")),
                        "active_profile": str(parsed.get("active_profile") or "default"),
                        "active_profile_name": str(
                            parsed.get("active_profile_name") or "Global profile"
                        ),
                        "profile_mode": (
                            "pinned"
                            if str(parsed.get("profile_mode") or "").lower() == "pinned"
                            else "auto"
                        ),
                        "auto_match_reason": str(parsed.get("auto_match_reason") or ""),
                        "profiles": profs,
                        "selected_monitor": str(parsed.get("selected_monitor") or "auto"),
                        "live_monitor": str(parsed.get("live_monitor") or ""),
                        "monitor_summary": str(parsed.get("monitor_summary") or "Auto"),
                        "monitor_policies": policies,
                        "detected_monitors": detected,
                    }
            except Exception:
                next_state = None

        if next_state is None:
            next_state = self._empty_state()

        changed = next_state != prev
        if changed:
            icon_changed = (
                next_state["online"] != prev["online"]
                or next_state["hyperhdr"] != prev["hyperhdr"]
                or next_state["pipe"] != prev["pipe"]
            )
            self.state = next_state
            if icon_changed:
                self.icon_bytes = build_icon_pixmap_24(
                    next_state["online"],
                    next_state["hyperhdr"],
                    next_state["pipe"],
                )
            self._rebuild_menu_model()
        return changed

    def _status_summary_line(self) -> str:
        st = self.state
        if not st["online"]:
            return "HyperLED: Backend Offline"
        hdr_txt = "HyperHDR On" if st["hyperhdr"] else "HyperHDR Off"
        if st["pipe"]:
            cap_txt = "Capture Active"
        elif st["paused"]:
            cap_txt = "Capture Paused"
        else:
            cap_txt = "Capture Off"
        prof_txt = st["active_profile_name"] or "Global profile"
        prof_mode = "Pinned" if st.get("profile_mode") == "pinned" else "Auto"
        return f"{hdr_txt} · {cap_txt} · {prof_txt} ({prof_mode})"

    def _rebuild_menu_model(self) -> None:
        st = self.state
        online = bool(st["online"])
        active_prof = str(st["active_profile"] or "default")
        active_prof_name = str(st["active_profile_name"] or "Global profile")
        is_pinned = st.get("profile_mode") == "pinned"
        sel_mon = str(st["selected_monitor"] or "auto")
        mon_summary = str(st["monitor_summary"] or "Auto")

        actions: dict[int, tuple[str, str]] = {
            ID_TOGGLE_HDR: ("TOGGLE_HYPERHDR", ""),
            ID_TOGGLE_PIPE: ("TOGGLE_PIPE", ""),
            ID_OPEN_WEB_PROFILE: ("OPEN_WEB", "profile"),
            ID_OPEN_WEB_HARDWARE: ("OPEN_WEB", "led-hardware"),
            ID_PROFILE_AUTO: ("SET_PROFILE_AUTO", ""),
        }

        auto_lbl = (
            f"Auto ({active_prof_name})"
            if not is_pinned
            else "Auto (Resume Autodetection)"
        )
        profile_children: list[dict[str, Any]] = [
            {
                "id": ID_PROFILE_AUTO,
                "props": {
                    "label": ("s", auto_lbl),
                    "enabled": ("b", online),
                    "visible": ("b", True),
                    "toggle-type": ("s", "radio"),
                    "toggle-state": ("i", 0 if is_pinned else 1),
                },
                "children": [],
            },
            {
                "id": ID_PROFILE_SEP,
                "props": {
                    "type": ("s", "separator"),
                    "visible": ("b", True),
                },
                "children": [],
            },
        ]
        for idx, prof in enumerate(st["profiles"]):
            pid = str(prof.get("id") or "").strip()
            if not pid:
                continue
            pname = str(prof.get("name") or pid).strip() or pid
            item_id = ID_PROFILE_BASE + idx
            is_checked = 1 if (is_pinned and pid == active_prof) else 0
            profile_children.append(
                {
                    "id": item_id,
                    "props": {
                        "label": ("s", pname),
                        "enabled": ("b", online),
                        "visible": ("b", True),
                        "toggle-type": ("s", "radio"),
                        "toggle-state": ("i", is_checked),
                    },
                    "children": [],
                }
            )
            actions[item_id] = ("APPLY_PROFILE", pid)

        monitor_children: list[dict[str, Any]] = []
        policy_ids_lower: set[str] = set()
        for idx, pol in enumerate(st["monitor_policies"]):
            pol_id = str(pol.get("id") or "").strip()
            if not pol_id:
                continue
            policy_ids_lower.add(pol_id.lower())
            pol_label = str(pol.get("label") or pol_id).strip() or pol_id
            item_id = ID_MONITOR_POLICY_BASE + idx
            is_checked = 1 if pol_id.lower() == sel_mon.lower() else 0
            monitor_children.append(
                {
                    "id": item_id,
                    "props": {
                        "label": ("s", pol_label),
                        "enabled": ("b", online),
                        "visible": ("b", True),
                        "toggle-type": ("s", "radio"),
                        "toggle-state": ("i", is_checked),
                    },
                    "children": [],
                }
            )
            actions[item_id] = ("SET_MONITOR", pol_id)

        monitor_children.append(
            {
                "id": ID_MONITOR_SEP,
                "props": {
                    "type": ("s", "separator"),
                    "visible": ("b", True),
                },
                "children": [],
            }
        )

        detected = st["detected_monitors"]
        if detected:
            for idx, mon in enumerate(detected):
                mon_id = str(mon.get("id") or "").strip()
                if not mon_id:
                    continue
                base_lbl = str(mon.get("label") or mon_id).strip() or mon_id
                is_sel = mon_id == sel_mon and sel_mon.lower() not in policy_ids_lower
                if mon.get("is_live") and not is_sel:
                    lbl = f"{base_lbl} [Active]"
                else:
                    lbl = base_lbl
                item_id = ID_MONITOR_DETECTED_BASE + idx
                monitor_children.append(
                    {
                        "id": item_id,
                        "props": {
                            "label": ("s", lbl),
                            "enabled": ("b", online),
                            "visible": ("b", True),
                            "toggle-type": ("s", "radio"),
                            "toggle-state": ("i", 1 if is_sel else 0),
                        },
                        "children": [],
                    }
                )
                actions[item_id] = ("SET_MONITOR", mon_id)
        else:
            monitor_children.append(
                {
                    "id": ID_MONITOR_DETECTED_BASE,
                    "props": {
                        "label": ("s", "No DRM monitors detected"),
                        "enabled": ("b", False),
                        "visible": ("b", True),
                    },
                    "children": [],
                }
            )

        root_children: list[dict[str, Any]] = [
            {
                "id": ID_STATUS,
                "props": {
                    "label": ("s", self._status_summary_line()),
                    "enabled": ("b", False),
                    "visible": ("b", True),
                },
                "children": [],
            },
            {
                "id": ID_SEP_TOP,
                "props": {
                    "type": ("s", "separator"),
                    "visible": ("b", True),
                },
                "children": [],
            },
            {
                "id": ID_TOGGLE_HDR,
                "props": {
                    "label": (
                        "s",
                        "Stop HyperHDR" if st["hyperhdr"] else "Start HyperHDR",
                    ),
                    "enabled": ("b", online),
                    "visible": ("b", True),
                },
                "children": [],
            },
            {
                "id": ID_TOGGLE_PIPE,
                "props": {
                    "label": (
                        "s",
                        "Pause Screen Capture" if st["pipe"] else "Start Screen Capture",
                    ),
                    "enabled": ("b", online),
                    "visible": ("b", True),
                },
                "children": [],
            },
            {
                "id": ID_PROFILE_SUBMENU,
                "props": {
                    "label": (
                        "s",
                        f"Profile: {active_prof_name} ({'Pinned' if is_pinned else 'Auto'})",
                    ),
                    "enabled": ("b", online),
                    "visible": ("b", True),
                    "children-display": ("s", "submenu"),
                },
                "children": profile_children,
            },
            {
                "id": ID_MONITOR_SUBMENU,
                "props": {
                    "label": ("s", f"Monitor: {mon_summary}"),
                    "enabled": ("b", online),
                    "visible": ("b", True),
                    "children-display": ("s", "submenu"),
                },
                "children": monitor_children,
            },
            {
                "id": ID_SEP_WEB,
                "props": {
                    "type": ("s", "separator"),
                    "visible": ("b", True),
                },
                "children": [],
            },
            {
                "id": ID_OPEN_WEB_PROFILE,
                "props": {
                    "label": ("s", "Configure HyperLED (Web UI)..."),
                    "enabled": ("b", online),
                    "visible": ("b", True),
                },
                "children": [],
            },
            {
                "id": ID_OPEN_WEB_HARDWARE,
                "props": {
                    "label": ("s", "LED Hardware & Layout Setup..."),
                    "enabled": ("b", online),
                    "visible": ("b", True),
                },
                "children": [],
            },
        ]

        root_node: dict[str, Any] = {
            "id": ID_ROOT,
            "props": {"children-display": ("s", "submenu")},
            "children": root_children,
        }
        nodes_map: dict[int, dict[str, Any]] = {}

        def _index(node: dict[str, Any]) -> None:
            nodes_map[int(node["id"])] = node
            for ch in node["children"]:
                _index(ch)

        _index(root_node)
        self._menu_tree = root_node
        self._nodes_by_id = nodes_map
        self._click_actions = actions

    # ---------------------------------------------------
    # Low-level sd-bus message serialization helpers
    # ---------------------------------------------------

    def _append_str(self, msg: ctypes.c_void_p, dtype: bytes, text: str) -> int:
        raw = ctypes.c_char_p(text.encode("utf-8"))
        return self.lib.sd_bus_message_append_basic(msg, dtype, raw)

    def _append_int32(self, msg: ctypes.c_void_p, val: int) -> int:
        cval = ctypes.c_int32(int(val))
        return self.lib.sd_bus_message_append_basic(msg, b"i", ctypes.byref(cval))

    def _append_uint32(self, msg: ctypes.c_void_p, val: int) -> int:
        cval = ctypes.c_uint32(int(val) & 0xFFFFFFFF)
        return self.lib.sd_bus_message_append_basic(msg, b"u", ctypes.byref(cval))

    def _append_bool(self, msg: ctypes.c_void_p, val: bool) -> int:
        cval = ctypes.c_int(1 if val else 0)
        return self.lib.sd_bus_message_append_basic(msg, b"b", ctypes.byref(cval))

    def _append_variant_basic(self, msg: ctypes.c_void_p, vtype: str, val: Any) -> int:
        sig = vtype.encode("ascii")
        rc = self.lib.sd_bus_message_open_container(msg, b"v", sig)
        if rc < 0:
            return rc
        if vtype in ("s", "o"):
            rc = self._append_str(msg, sig, str(val))
        elif vtype == "b":
            rc = self._append_bool(msg, bool(val))
        elif vtype == "i":
            rc = self._append_int32(msg, int(val))
        elif vtype == "u":
            rc = self._append_uint32(msg, int(val))
        else:
            return -22
        if rc < 0:
            return rc
        return self.lib.sd_bus_message_close_container(msg)

    def _append_dict_entry_variant(
        self,
        msg: ctypes.c_void_p,
        key: str,
        vtype: str,
        val: Any,
    ) -> int:
        rc = self.lib.sd_bus_message_open_container(msg, b"e", b"sv")
        if rc < 0:
            return rc
        rc = self._append_str(msg, b"s", key)
        if rc < 0:
            return rc
        rc = self._append_variant_basic(msg, vtype, val)
        if rc < 0:
            return rc
        return self.lib.sd_bus_message_close_container(msg)

    def _append_pixmap_array(self, msg: ctypes.c_void_p, pixmap: bytes | None) -> int:
        rc = self.lib.sd_bus_message_open_container(msg, b"a", b"(iiay)")
        if rc < 0:
            return rc
        if pixmap:
            rc = self.lib.sd_bus_message_open_container(msg, b"r", b"iiay")
            if rc < 0:
                return rc
            if self._append_int32(msg, 24) < 0 or self._append_int32(msg, 24) < 0:
                return -1
            arr = (ctypes.c_uint8 * len(pixmap)).from_buffer_copy(pixmap)
            rc = self.lib.sd_bus_message_append_array(
                msg,
                b"y",
                ctypes.cast(arr, ctypes.c_void_p),
                ctypes.c_size_t(len(pixmap)),
            )
            if rc < 0:
                return rc
            rc = self.lib.sd_bus_message_close_container(msg)
            if rc < 0:
                return rc
        return self.lib.sd_bus_message_close_container(msg)

    def _append_tooltip(self, msg: ctypes.c_void_p) -> int:
        rc = self.lib.sd_bus_message_open_container(msg, b"r", b"sa(iiay)ss")
        if rc < 0:
            return rc
        if self._append_str(msg, b"s", "") < 0:
            return -1
        if self._append_pixmap_array(msg, None) < 0:
            return -1
        if self._append_str(msg, b"s", "HyperLED") < 0:
            return -1
        if self._append_str(msg, b"s", self._status_summary_line()) < 0:
            return -1
        return self.lib.sd_bus_message_close_container(msg)

    def _append_sni_property_variant(self, msg: ctypes.c_void_p, prop: str) -> int:
        if prop == "Category":
            return self._append_variant_basic(msg, "s", "ApplicationStatus")
        if prop == "Id":
            return self._append_variant_basic(msg, "s", "hyperled")
        if prop == "Title":
            return self._append_variant_basic(msg, "s", "HyperLED")
        if prop == "Status":
            return self._append_variant_basic(msg, "s", "Active")
        if prop == "WindowId":
            return self._append_variant_basic(msg, "i", 0)
        if prop in (
            "IconName",
            "IconThemePath",
            "OverlayIconName",
            "AttentionIconName",
            "AttentionMovieName",
        ):
            return self._append_variant_basic(msg, "s", "")
        if prop == "ItemIsMenu":
            return self._append_variant_basic(msg, "b", False)
        if prop == "Menu":
            return self._append_variant_basic(msg, "o", MENU_OBJ_PATH)
        if prop == "IconPixmap":
            if self.lib.sd_bus_message_open_container(msg, b"v", b"a(iiay)") < 0:
                return -1
            if self._append_pixmap_array(msg, self.icon_bytes) < 0:
                return -1
            return self.lib.sd_bus_message_close_container(msg)
        if prop in ("OverlayIconPixmap", "AttentionIconPixmap"):
            if self.lib.sd_bus_message_open_container(msg, b"v", b"a(iiay)") < 0:
                return -1
            if self._append_pixmap_array(msg, None) < 0:
                return -1
            return self.lib.sd_bus_message_close_container(msg)
        if prop == "ToolTip":
            if self.lib.sd_bus_message_open_container(msg, b"v", b"(sa(iiay)ss)") < 0:
                return -1
            if self._append_tooltip(msg) < 0:
                return -1
            return self.lib.sd_bus_message_close_container(msg)
        return -22

    def _append_menu_iface_property_variant(self, msg: ctypes.c_void_p, prop: str) -> int:
        if prop == "Version":
            return self._append_variant_basic(msg, "u", 3)
        if prop == "TextDirection":
            return self._append_variant_basic(msg, "s", "ltr")
        if prop == "Status":
            return self._append_variant_basic(msg, "s", "normal")
        if prop == "IconThemePath":
            if self.lib.sd_bus_message_open_container(msg, b"v", b"as") < 0:
                return -1
            if self.lib.sd_bus_message_open_container(msg, b"a", b"s") < 0:
                return -1
            if self.lib.sd_bus_message_close_container(msg) < 0:
                return -1
            return self.lib.sd_bus_message_close_container(msg)
        return -22

    def _append_layout_node(
        self,
        msg: ctypes.c_void_p,
        node: dict[str, Any],
        depth: int,
        prop_filter: set[str],
    ) -> int:
        rc = self.lib.sd_bus_message_open_container(msg, b"r", b"ia{sv}av")
        if rc < 0:
            return rc
        if self._append_int32(msg, int(node["id"])) < 0:
            return -1

        if self.lib.sd_bus_message_open_container(msg, b"a", b"{sv}") < 0:
            return -1
        for k, (vtype, val) in node["props"].items():
            if prop_filter and k not in prop_filter:
                continue
            if self._append_dict_entry_variant(msg, k, vtype, val) < 0:
                return -1
        if self.lib.sd_bus_message_close_container(msg) < 0:
            return -1

        if self.lib.sd_bus_message_open_container(msg, b"a", b"v") < 0:
            return -1
        if depth != 0:
            next_depth = -1 if depth < 0 else depth - 1
            for child in node["children"]:
                if self.lib.sd_bus_message_open_container(msg, b"v", b"(ia{sv}av)") < 0:
                    return -1
                if self._append_layout_node(msg, child, next_depth, prop_filter) < 0:
                    return -1
                if self.lib.sd_bus_message_close_container(msg) < 0:
                    return -1
        if self.lib.sd_bus_message_close_container(msg) < 0:
            return -1

        return self.lib.sd_bus_message_close_container(msg)

    def _read_string_array(self, msg: ctypes.c_void_p) -> list[str]:
        items: list[str] = []
        if self.lib.sd_bus_message_enter_container(msg, b"a", b"s") < 0:
            return items
        while True:
            s_ptr = ctypes.c_char_p()
            rc = self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(s_ptr))
            if rc <= 0:
                break
            if s_ptr.value:
                items.append(s_ptr.value.decode("utf-8", errors="replace"))
        self.lib.sd_bus_message_exit_container(msg)
        return items

    def _read_int_array(self, msg: ctypes.c_void_p) -> list[int]:
        items: list[int] = []
        if self.lib.sd_bus_message_enter_container(msg, b"a", b"i") < 0:
            return items
        while True:
            val = ctypes.c_int32(0)
            rc = self.lib.sd_bus_message_read_basic(msg, b"i", ctypes.byref(val))
            if rc <= 0:
                break
            items.append(int(val.value))
        self.lib.sd_bus_message_exit_container(msg)
        return items

    def _send_empty_return(self, req_msg: ctypes.c_void_p) -> int:
        rep = ctypes.c_void_p()
        if self.lib.sd_bus_message_new_method_return(req_msg, ctypes.byref(rep)) < 0:
            return 0
        try:
            self.lib.sd_bus_send(self.bus, rep, None)
            return 1
        finally:
            self.lib.sd_bus_message_unref(rep)

    # ---------------------------------------------------
    # D-Bus Signals & Registration
    # ---------------------------------------------------

    def register_with_watcher(self) -> bool:
        call_msg = ctypes.c_void_p()
        rc = self.lib.sd_bus_message_new_method_call(
            self.bus,
            ctypes.byref(call_msg),
            WATCHER_BUS_NAME.encode("utf-8"),
            WATCHER_OBJ_PATH.encode("utf-8"),
            WATCHER_IFACE.encode("utf-8"),
            b"RegisterStatusNotifierItem",
        )
        if rc < 0 or not call_msg.value:
            return False

        reply_msg = ctypes.c_void_p()
        err = SdBusError(None, None, 0)
        try:
            if self._append_str(call_msg, b"s", self.sni_bus_name) < 0:
                return False
            rc = self.lib.sd_bus_call(
                self.bus,
                call_msg,
                2_000_000,
                ctypes.byref(err),
                ctypes.byref(reply_msg),
            )
            return rc >= 0
        finally:
            if reply_msg.value:
                self.lib.sd_bus_message_unref(reply_msg)
            self.lib.sd_bus_message_unref(call_msg)
            self.lib.sd_bus_error_free(ctypes.byref(err))

    def emit_updates(self) -> None:
        self.revision += 1

        for sig_name in (b"NewIcon", b"NewToolTip"):
            sig = ctypes.c_void_p()
            if (
                self.lib.sd_bus_message_new_signal(
                    self.bus,
                    ctypes.byref(sig),
                    SNI_OBJ_PATH.encode("utf-8"),
                    SNI_IFACE.encode("utf-8"),
                    sig_name,
                )
                >= 0
                and sig.value
            ):
                self.lib.sd_bus_send(self.bus, sig, None)
                self.lib.sd_bus_message_unref(sig)

        # Hosts (libdbusmenu-qt / KDE Plasma) toggle a clicked radio item locally
        # and only re-fetch one level below the parent named in LayoutUpdated, so
        # radio items inside submenus never learn that their siblings were
        # unchecked. Push authoritative properties for every item explicitly and
        # invalidate each submenu as well as the root.
        self._emit_items_properties_updated()
        for parent_id in (ID_ROOT, ID_PROFILE_SUBMENU, ID_MONITOR_SUBMENU):
            lay_sig = ctypes.c_void_p()
            if (
                self.lib.sd_bus_message_new_signal(
                    self.bus,
                    ctypes.byref(lay_sig),
                    MENU_OBJ_PATH.encode("utf-8"),
                    MENU_IFACE.encode("utf-8"),
                    b"LayoutUpdated",
                )
                >= 0
                and lay_sig.value
            ):
                self._append_uint32(lay_sig, self.revision)
                self._append_int32(lay_sig, parent_id)
                self.lib.sd_bus_send(self.bus, lay_sig, None)
                self.lib.sd_bus_message_unref(lay_sig)

    def _emit_items_properties_updated(self) -> None:
        """Emit ``ItemsPropertiesUpdated`` with the full property set of every menu item."""
        sig = ctypes.c_void_p()
        if (
            self.lib.sd_bus_message_new_signal(
                self.bus,
                ctypes.byref(sig),
                MENU_OBJ_PATH.encode("utf-8"),
                MENU_IFACE.encode("utf-8"),
                b"ItemsPropertiesUpdated",
            )
            < 0
            or not sig.value
        ):
            return
        try:
            if self.lib.sd_bus_message_open_container(sig, b"a", b"(ia{sv})") < 0:
                return
            for item_id, node in self._nodes_by_id.items():
                if item_id == ID_ROOT:
                    continue
                if self.lib.sd_bus_message_open_container(sig, b"r", b"ia{sv}") < 0:
                    return
                self._append_int32(sig, item_id)
                if self.lib.sd_bus_message_open_container(sig, b"a", b"{sv}") < 0:
                    return
                for k, (vtype, val) in node["props"].items():
                    if self._append_dict_entry_variant(sig, k, vtype, val) < 0:
                        return
                self.lib.sd_bus_message_close_container(sig)
                self.lib.sd_bus_message_close_container(sig)
            self.lib.sd_bus_message_close_container(sig)
            # removedProps: a(ias) (empty)
            if self.lib.sd_bus_message_open_container(sig, b"a", b"(ias)") < 0:
                return
            self.lib.sd_bus_message_close_container(sig)
            self.lib.sd_bus_send(self.bus, sig, None)
        finally:
            self.lib.sd_bus_message_unref(sig)

    def _handle_item_click(self, item_id: int) -> None:
        action = self._click_actions.get(int(item_id))
        if action is None:
            return
        cmd, arg = action
        wire_cmd = f"{cmd} {arg}".strip()
        self.ipc.request(wire_cmd, timeout=3.0)
        if cmd != "OPEN_WEB":
            self.refresh_status()
        # Always re-sync: even re-clicking the already selected radio item makes
        # the host flip it locally although our model did not change.
        self.emit_updates()

    # ---------------------------------------------------
    # Object & Match Callbacks
    # ---------------------------------------------------

    def _on_name_lost_signal(
        self,
        msg: ctypes.c_void_p,
        _userdata: ctypes.c_void_p,
        _ret_err: Any,
    ) -> int:
        lost_ptr = ctypes.c_char_p()
        if self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(lost_ptr)) > 0:
            lost = (lost_ptr.value or b"").decode("utf-8", errors="replace")
            if lost == SINGLETON_BUS_NAME:
                # Replaced by a newer HyperLED tray instance; exit immediately.
                self.running = False
        return 0

    def _on_watcher_owner_changed(
        self,
        msg: ctypes.c_void_p,
        _userdata: ctypes.c_void_p,
        _ret_err: Any,
    ) -> int:
        name_p = ctypes.c_char_p()
        old_p = ctypes.c_char_p()
        new_p = ctypes.c_char_p()
        if self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(name_p)) <= 0:
            return 0
        if self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(old_p)) <= 0:
            return 0
        if self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(new_p)) <= 0:
            return 0
        name = (name_p.value or b"").decode("utf-8", errors="replace")
        new_owner = (new_p.value or b"").decode("utf-8", errors="replace")
        if name == WATCHER_BUS_NAME:
            if new_owner:
                self.register_with_watcher()
            else:
                # Desktop tray host disappeared (e.g. switched back to Gaming Mode).
                self.running = False
        return 0

    def _on_sni_message(
        self,
        msg: ctypes.c_void_p,
        _userdata: ctypes.c_void_p,
        _ret_err: Any,
    ) -> int:
        iface = (self.lib.sd_bus_message_get_interface(msg) or b"").decode(
            "utf-8", errors="replace"
        )
        member = (self.lib.sd_bus_message_get_member(msg) or b"").decode(
            "utf-8", errors="replace"
        )

        if iface == DBUS_INTROSPECT_IFACE and member == "Introspect":
            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                self._append_str(rep, b"s", SNI_INTROSPECT_XML)
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        if iface == DBUS_PROPS_IFACE:
            if member == "Get":
                if_p = ctypes.c_char_p()
                pr_p = ctypes.c_char_p()
                if (
                    self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(if_p)) < 0
                    or self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(pr_p)) < 0
                ):
                    return 0
                prop = (pr_p.value or b"").decode("utf-8", errors="replace")
                rep = ctypes.c_void_p()
                if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                    return 0
                try:
                    if self._append_sni_property_variant(rep, prop) < 0:
                        return 0
                    self.lib.sd_bus_send(self.bus, rep, None)
                    return 1
                finally:
                    self.lib.sd_bus_message_unref(rep)

            if member == "GetAll":
                rep = ctypes.c_void_p()
                if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                    return 0
                try:
                    if self.lib.sd_bus_message_open_container(rep, b"a", b"{sv}") < 0:
                        return 0
                    for prop in (
                        "Category",
                        "Id",
                        "Title",
                        "Status",
                        "WindowId",
                        "IconName",
                        "IconThemePath",
                        "IconPixmap",
                        "OverlayIconName",
                        "OverlayIconPixmap",
                        "AttentionIconName",
                        "AttentionIconPixmap",
                        "AttentionMovieName",
                        "ToolTip",
                        "ItemIsMenu",
                        "Menu",
                    ):
                        if self.lib.sd_bus_message_open_container(rep, b"e", b"sv") < 0:
                            return 0
                        self._append_str(rep, b"s", prop)
                        self._append_sni_property_variant(rep, prop)
                        self.lib.sd_bus_message_close_container(rep)
                    self.lib.sd_bus_message_close_container(rep)
                    self.lib.sd_bus_send(self.bus, rep, None)
                    return 1
                finally:
                    self.lib.sd_bus_message_unref(rep)

        if iface == SNI_IFACE:
            if member == "Activate":
                self.ipc.request("OPEN_WEB profile", timeout=2.5)
                return self._send_empty_return(msg)
            if member == "SecondaryActivate":
                self.ipc.request("TOGGLE_PIPE", timeout=2.5)
                self.refresh_status()
                self.emit_updates()
                return self._send_empty_return(msg)
            if member in ("ContextMenu", "Scroll"):
                return self._send_empty_return(msg)

        return 0

    def _on_menu_message(
        self,
        msg: ctypes.c_void_p,
        _userdata: ctypes.c_void_p,
        _ret_err: Any,
    ) -> int:
        iface = (self.lib.sd_bus_message_get_interface(msg) or b"").decode(
            "utf-8", errors="replace"
        )
        member = (self.lib.sd_bus_message_get_member(msg) or b"").decode(
            "utf-8", errors="replace"
        )

        if iface == DBUS_INTROSPECT_IFACE and member == "Introspect":
            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                self._append_str(rep, b"s", MENU_INTROSPECT_XML)
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        if iface == DBUS_PROPS_IFACE:
            if member == "Get":
                if_p = ctypes.c_char_p()
                pr_p = ctypes.c_char_p()
                if (
                    self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(if_p)) < 0
                    or self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(pr_p)) < 0
                ):
                    return 0
                prop = (pr_p.value or b"").decode("utf-8", errors="replace")
                rep = ctypes.c_void_p()
                if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                    return 0
                try:
                    if self._append_menu_iface_property_variant(rep, prop) < 0:
                        return 0
                    self.lib.sd_bus_send(self.bus, rep, None)
                    return 1
                finally:
                    self.lib.sd_bus_message_unref(rep)

            if member == "GetAll":
                rep = ctypes.c_void_p()
                if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                    return 0
                try:
                    self.lib.sd_bus_message_open_container(rep, b"a", b"{sv}")
                    for prop in ("Version", "TextDirection", "Status", "IconThemePath"):
                        self.lib.sd_bus_message_open_container(rep, b"e", b"sv")
                        self._append_str(rep, b"s", prop)
                        self._append_menu_iface_property_variant(rep, prop)
                        self.lib.sd_bus_message_close_container(rep)
                    self.lib.sd_bus_message_close_container(rep)
                    self.lib.sd_bus_send(self.bus, rep, None)
                    return 1
                finally:
                    self.lib.sd_bus_message_unref(rep)

        if iface != MENU_IFACE:
            return 0

        if member == "GetLayout":
            parent_id = ctypes.c_int32(0)
            rec_depth = ctypes.c_int32(-1)
            if (
                self.lib.sd_bus_message_read_basic(msg, b"i", ctypes.byref(parent_id)) < 0
                or self.lib.sd_bus_message_read_basic(msg, b"i", ctypes.byref(rec_depth)) < 0
            ):
                return 0
            prop_names = set(self._read_string_array(msg))
            target_node = self._nodes_by_id.get(int(parent_id.value))
            if target_node is None:
                target_node = {"id": int(parent_id.value), "props": {}, "children": []}

            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                self._append_uint32(rep, self.revision)
                if self._append_layout_node(rep, target_node, int(rec_depth.value), prop_names) < 0:
                    return 0
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        if member == "GetGroupProperties":
            ids = self._read_int_array(msg)
            prop_names = set(self._read_string_array(msg))
            wanted = list(self._nodes_by_id.keys()) if not ids else ids

            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                self.lib.sd_bus_message_open_container(rep, b"a", b"(ia{sv})")
                for item_id in wanted:
                    node = self._nodes_by_id.get(int(item_id))
                    if node is None:
                        continue
                    self.lib.sd_bus_message_open_container(rep, b"r", b"ia{sv}")
                    self._append_int32(rep, int(node["id"]))
                    self.lib.sd_bus_message_open_container(rep, b"a", b"{sv}")
                    for k, (vtype, val) in node["props"].items():
                        if prop_names and k not in prop_names:
                            continue
                        self._append_dict_entry_variant(rep, k, vtype, val)
                    self.lib.sd_bus_message_close_container(rep)
                    self.lib.sd_bus_message_close_container(rep)
                self.lib.sd_bus_message_close_container(rep)
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        if member == "GetProperty":
            item_id = ctypes.c_int32(0)
            name_p = ctypes.c_char_p()
            if (
                self.lib.sd_bus_message_read_basic(msg, b"i", ctypes.byref(item_id)) < 0
                or self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(name_p)) < 0
            ):
                return 0
            prop_name = (name_p.value or b"").decode("utf-8", errors="replace")
            node = self._nodes_by_id.get(int(item_id.value))
            entry = node["props"].get(prop_name) if node else None

            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                if entry is not None:
                    self._append_variant_basic(rep, entry[0], entry[1])
                else:
                    self._append_variant_basic(rep, "s", "")
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        if member == "AboutToShow":
            item_id = ctypes.c_int32(0)
            self.lib.sd_bus_message_read_basic(msg, b"i", ctypes.byref(item_id))
            changed = self.refresh_status()
            if changed:
                self.revision += 1
            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                self._append_bool(rep, changed)
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        if member == "AboutToShowGroup":
            ids = self._read_int_array(msg)
            changed = self.refresh_status()
            if changed:
                self.revision += 1
            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                self.lib.sd_bus_message_open_container(rep, b"a", b"i")
                if changed:
                    for item_id in ids or [ID_ROOT]:
                        self._append_int32(rep, item_id)
                self.lib.sd_bus_message_close_container(rep)
                # idErrors: empty ai
                self.lib.sd_bus_message_open_container(rep, b"a", b"i")
                self.lib.sd_bus_message_close_container(rep)
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        if member == "Event":
            item_id = ctypes.c_int32(0)
            ev_p = ctypes.c_char_p()
            if (
                self.lib.sd_bus_message_read_basic(msg, b"i", ctypes.byref(item_id)) < 0
                or self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(ev_p)) < 0
            ):
                return 0
            self.lib.sd_bus_message_skip(msg, b"vu")
            ev_name = (ev_p.value or b"").decode("utf-8", errors="replace")
            if ev_name == "clicked":
                self._handle_item_click(int(item_id.value))
            return self._send_empty_return(msg)

        if member == "EventGroup":
            clicked_ids: list[int] = []
            if self.lib.sd_bus_message_enter_container(msg, b"a", b"(isvu)") >= 0:
                while self.lib.sd_bus_message_enter_container(msg, b"r", b"isvu") > 0:
                    item_id = ctypes.c_int32(0)
                    ev_p = ctypes.c_char_p()
                    self.lib.sd_bus_message_read_basic(msg, b"i", ctypes.byref(item_id))
                    self.lib.sd_bus_message_read_basic(msg, b"s", ctypes.byref(ev_p))
                    self.lib.sd_bus_message_skip(msg, b"vu")
                    self.lib.sd_bus_message_exit_container(msg)
                    ev_name = (ev_p.value or b"").decode("utf-8", errors="replace")
                    if ev_name == "clicked":
                        clicked_ids.append(int(item_id.value))
                self.lib.sd_bus_message_exit_container(msg)

            for cid in clicked_ids:
                self._handle_item_click(cid)

            rep = ctypes.c_void_p()
            if self.lib.sd_bus_message_new_method_return(msg, ctypes.byref(rep)) < 0:
                return 0
            try:
                self.lib.sd_bus_message_open_container(rep, b"a", b"i")
                self.lib.sd_bus_message_close_container(rep)
                self.lib.sd_bus_send(self.bus, rep, None)
                return 1
            finally:
                self.lib.sd_bus_message_unref(rep)

        return 0

    def start(self) -> int:
        # 1. Claim singleton name (atomically replaces any previous HyperLED tray instance)
        rc = self.lib.sd_bus_request_name(
            self.bus,
            SINGLETON_BUS_NAME.encode("utf-8"),
            SD_BUS_NAME_ALLOW_REPLACEMENT | SD_BUS_NAME_REPLACE_EXISTING,
        )
        if rc < 0:
            sys.stderr.write(
                f"hyperled-tray: could not claim singleton bus name {SINGLETON_BUS_NAME} ({rc})\n"
            )
            return 1

        slot_lost = ctypes.c_void_p()
        if (
            self.lib.sd_bus_add_match(
                self.bus,
                ctypes.byref(slot_lost),
                b"type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',member='NameLost'",
                self._lost_cb,
                None,
            )
            >= 0
            and slot_lost.value
        ):
            self._slots.append(slot_lost)

        # 2. Export /StatusNotifierItem and /MenuBar
        slot_sni = ctypes.c_void_p()
        rc = self.lib.sd_bus_add_object(
            self.bus,
            ctypes.byref(slot_sni),
            SNI_OBJ_PATH.encode("utf-8"),
            self._sni_cb,
            None,
        )
        if rc < 0:
            sys.stderr.write(f"hyperled-tray: failed adding {SNI_OBJ_PATH} ({rc})\n")
            return 1
        self._slots.append(slot_sni)

        slot_menu = ctypes.c_void_p()
        rc = self.lib.sd_bus_add_object(
            self.bus,
            ctypes.byref(slot_menu),
            MENU_OBJ_PATH.encode("utf-8"),
            self._menu_cb,
            None,
        )
        if rc < 0:
            sys.stderr.write(f"hyperled-tray: failed adding {MENU_OBJ_PATH} ({rc})\n")
            return 1
        self._slots.append(slot_menu)

        # 3. Request SNI bus name & watch StatusNotifierWatcher
        rc = self.lib.sd_bus_request_name(self.bus, self.sni_bus_name.encode("utf-8"), 0)
        if rc < 0:
            sys.stderr.write(
                f"hyperled-tray: failed requesting {self.sni_bus_name} ({rc})\n"
            )
            return 1

        slot_watcher = ctypes.c_void_p()
        if (
            self.lib.sd_bus_add_match(
                self.bus,
                ctypes.byref(slot_watcher),
                f"type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='{WATCHER_BUS_NAME}'".encode(
                    "utf-8"
                ),
                self._watcher_cb,
                None,
            )
            >= 0
            and slot_watcher.value
        ):
            self._slots.append(slot_watcher)

        self.refresh_status()
        if not self.register_with_watcher():
            sys.stderr.write("hyperled-tray: StatusNotifierWatcher not active\n")
            return 1

        poller = select.poll()
        # Self-pipe: SIGTERM/SIGINT write a byte here (signal.set_wakeup_fd) so the
        # poll() below returns immediately instead of after its 2 s timeout.
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_r, False)
        os.set_blocking(wake_w, False)
        prev_wakeup_fd = signal.set_wakeup_fd(wake_w)
        poller.register(wake_r, select.POLLIN)
        try:
            return self._run_loop(poller, wake_r)
        finally:
            signal.set_wakeup_fd(prev_wakeup_fd)
            os.close(wake_r)
            os.close(wake_w)

    def _run_loop(self, poller: "select.poll", wake_r: int) -> int:
        last_poll = time.monotonic()
        while self.running:
            while True:
                prc = self.lib.sd_bus_process(self.bus, None)
                if prc < 0:
                    self.running = False
                    break
                if prc == 0 or not self.running:
                    break

            if not self.running:
                break

            fd = self.lib.sd_bus_get_fd(self.bus)
            events = self.lib.sd_bus_get_events(self.bus)
            if fd >= 0 and events >= 0:
                poller.register(fd, events)
                try:
                    poller.poll(2000)
                except InterruptedError:
                    pass
                finally:
                    try:
                        poller.unregister(fd)
                    except KeyError:
                        pass
                try:
                    while os.read(wake_r, 64):
                        pass
                except (BlockingIOError, OSError):
                    pass
            else:
                time.sleep(0.25)

            now = time.monotonic()
            if self.running and (now - last_poll) >= 3.0:
                last_poll = now
                if not _watcher_has_owner(self.lib, self.bus):
                    break
                if self.refresh_status():
                    self.emit_updates()

        return 0

    def cleanup(self) -> None:
        for slot in reversed(self._slots):
            if slot.value:
                self.lib.sd_bus_slot_unref(slot)
        self._slots.clear()
        self.lib.sd_bus_release_name(self.bus, self.sni_bus_name.encode("utf-8"))
        self.lib.sd_bus_release_name(self.bus, SINGLETON_BUS_NAME.encode("utf-8"))
        self.lib.sd_bus_flush(self.bus)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hyperled-tray",
        description="HyperLED StatusNotifierItem & DBusMenu system tray helper.",
    )
    parser.add_argument(
        "-p",
        action="store_true",
        help="Probe whether org.kde.StatusNotifierWatcher has an active owner and exit",
    )
    parser.add_argument(
        "-s",
        default=_default_tray_sock_path(),
        help="Path to HyperLED tray.sock UNIX domain control socket",
    )
    args = parser.parse_args(argv)

    if args.p:
        return probe_watcher_only()

    try:
        lib = _load_sdbus()
    except OSError as e:
        sys.stderr.write(f"hyperled-tray: failed loading libsystemd.so.0: {e}\n")
        return 1

    bus = ctypes.c_void_p()
    rc = lib.sd_bus_open_user(ctypes.byref(bus))
    if rc < 0 or not bus.value:
        sys.stderr.write(f"hyperled-tray: failed opening user session D-Bus ({rc})\n")
        return 1

    daemon = HyperledTrayDaemon(lib, bus, args.s)

    def _stop_handler(_signum: int, _frame: Any) -> None:
        daemon.running = False

    signal.signal(signal.SIGINT, _stop_handler)
    signal.signal(signal.SIGTERM, _stop_handler)

    try:
        return daemon.start()
    finally:
        daemon.cleanup()
        lib.sd_bus_unref(bus)


if __name__ == "__main__":
    sys.exit(main())
