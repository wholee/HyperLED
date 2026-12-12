"""Headless HyperHDR LED controller discovery, schema normalization, and wizard helpers.

Provides pure-stdlib helpers and JSON-RPC payload builders for configuring
HyperHDR's ``device`` and ``leds`` sections over loopback ``:19444`` without
needing HyperHDR's legacy ``:8090`` Web UI:

- **Guided controller metadata & schema introspection** (``config/getschema``)
- **Hardware auto-discovery & blink/identify** (``leddevice/discover``,
  direct LAN WLED/DDP/UDP-Raw blink, active priority-channel blink, and
  native ``leddevice/identify``)
- **Permutation-invariant 2-click RGB byte-order solver** (``colorOrder``)
- **Physical LED #1 + wiring-direction hardware chase** (``leddevice/identify``
  with ``ledDeviceType: "blink"`` and ``blinkIndex``)
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from typing import Any


ALLOWED_COLOR_ORDERS = ("rgb", "rbg", "grb", "gbr", "brg", "bgr")
# Priority 2 outranks capture (240), external RPC clients (50-200), and background
# effects (254) while remaining within HyperHDR's clearable priority range (1..253).
WIZARD_PRIORITY = 2

# Subset of HyperHDR C++ drivers that actually override `LedDevice::identify(params)`.
# Other drivers (notably `DriverNetWled` and all serial/UDP stream drivers) inherit
# the empty `LedDevice::identify()` no-op in HyperHDR v22 and must be blinked via
# direct protocol packets or HyperHDR's active priority muxer.
NATIVE_HYPERHDR_IDENTIFY_DRIVERS = frozenset(
    {
        "atmoorb",
        "cololight",
        "lifx",
        "nanoleaf",
        "philipshue",
        "philipshuev2",
        "wiz",
        "yeelight",
        "zigbee2mqtt",
    }
)

# Curated metadata for the most common ambilight LED controllers so the UI can
# present guided setup cards while still falling back to `config/getschema` for
# every other compiled HyperHDR driver.
POPULAR_LED_CONTROLLERS: tuple[dict[str, Any], ...] = (
    {
        "type": "wled",
        "label": "WLED (Network Wi-Fi / Ethernet)",
        "category": "network",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "wled",
            "hostList": "NONE",
            "host": "",
            "port": 19446,
            "colorOrder": "rgb",
            "autoResume": True,
            "overwriteBrightness": False,
            "brightness": 255,
            "restoreOriginalState": True,
            "maxRetry": 60,
        },
    },
    {
        "type": "adalight",
        "label": "Adalight (USB Serial / Arduino / ESP / RP2040)",
        "category": "serial",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "adalight",
            "output": "auto",
            "rate": 1000000,
            "colorOrder": "rgb",
            "delayAfterConnect": 0,
            "awa_mode": False,
            "white_channel_calibration": False,
            "espHandshake": False,
        },
    },
    {
        "type": "ddp",
        "label": "DDP (Distributed Display Protocol / Network)",
        "category": "network",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "ddp",
            "host": "",
            "port": 4048,
            "colorOrder": "rgb",
        },
    },
    {
        "type": "udpraw",
        "label": "UDP Raw (Network RGB Stream)",
        "category": "network",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {
            "type": "udpraw",
            "host": "",
            "port": 5568,
            "colorOrder": "rgb",
        },
    },
    {
        "type": "skydimo",
        "label": "Skydimo (USB Serial Ambilight)",
        "category": "serial",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "skydimo",
            "output": "auto",
            "rate": 115200,
            "colorOrder": "rgb",
        },
    },
    {
        "type": "tpm2",
        "label": "TPM2 (USB Serial)",
        "category": "serial",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "tpm2",
            "output": "auto",
            "rate": 1000000,
            "colorOrder": "rgb",
        },
    },
    {
        "type": "karate",
        "label": "Karatelight (USB Serial)",
        "category": "serial",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "karate",
            "output": "auto",
            "rate": 38400,
            "colorOrder": "bgr",
        },
    },
    {
        "type": "philipshue",
        "label": "Philips Hue (Entertainment / Classic)",
        "category": "network",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "philipshue",
            "output": "",
            "username": "",
            "clientkey": "",
            "colorOrder": "rgb",
            "useEntertainmentAPI": True,
        },
    },
    {
        "type": "nanoleaf",
        "label": "Nanoleaf (Light Panels / Shapes / Lines)",
        "category": "network",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "nanoleaf",
            "host": "",
            "token": "",
            "colorOrder": "rgb",
        },
    },
    {
        "type": "cololight",
        "label": "Cololight (Network)",
        "category": "network",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "cololight",
            "host": "",
            "colorOrder": "rgb",
        },
    },
    {
        "type": "file",
        "label": "Debug / File Output (Disabled Hardware)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": False,
        "defaults": {
            "type": "file",
            "output": "/dev/null",
            "colorOrder": "rgb",
        },
    },
)


def normalize_color_order(raw: Any, fallback: str = "rgb") -> str:
    """Validate an RGB byte-order string (``rgb``, ``grb``, ``bgr``, etc.)."""
    clean = str(raw or "").strip().lower()
    return clean if clean in ALLOWED_COLOR_ORDERS else fallback


def resolve_rgb_byte_order(
    red_seen: str,
    green_seen: str,
    current_order: str = "rgb",
) -> str:
    """Compute the true physical ``colorOrder`` from 2-step RGB test observations.

    Unlike naive string substitution, this solver accounts for ``current_order``
    already active on the HyperHDR ``LedDevice`` when the Red ``[255, 0, 0]``
    and Green ``[0, 255, 0]`` test colors were emitted, so re-running the wizard
    when ``current_order != "rgb"`` remains 100% accurate.
    """
    cur = normalize_color_order(current_order, "rgb")
    r_obs = str(red_seen or "").strip().lower()
    g_obs = str(green_seen or "").strip().lower()

    if r_obs not in ("r", "g", "b") or g_obs not in ("r", "g", "b"):
        raise ValueError("Observed colors must each be 'r', 'g', or 'b'")
    if r_obs == g_obs:
        raise ValueError("Red and Green test observations must be distinct colors")

    remaining_obs = ({"r", "g", "b"} - {r_obs, g_obs}).pop()
    wire_channels = ["", "", ""]
    wire_channels[cur.index("r")] = r_obs
    wire_channels[cur.index("g")] = g_obs
    wire_channels[cur.index("b")] = remaining_obs
    resolved = "".join(wire_channels)
    if resolved not in ALLOWED_COLOR_ORDERS:
        raise ValueError(f"Invalid resolved byte order: {resolved}")
    return resolved


def build_rgb_wizard_color_payload(
    stage: str,
    duration_ms: int = 15000,
    tan: int = 51,
) -> dict[str, Any]:
    """Build a HyperHDR ``color`` or ``clear`` JSON-RPC payload for the RGB wizard."""
    clean = str(stage or "").strip().lower()
    if clean in ("clear", "stop", "off"):
        return {
            "command": "clear",
            "priority": WIZARD_PRIORITY,
            "tan": tan,
        }
    color_map = {
        "red": [255, 0, 0],
        "r": [255, 0, 0],
        "green": [0, 255, 0],
        "g": [0, 255, 0],
        "blue": [0, 0, 255],
        "b": [0, 0, 255],
        "cyan": [0, 220, 255],
        "white": [255, 255, 255],
        "black": [0, 0, 0],
    }
    rgb = color_map.get(clean)
    if rgb is None:
        raise ValueError(f"Unsupported RGB wizard stage: {stage}")
    return {
        "command": "color",
        "priority": WIZARD_PRIORITY,
        "color": rgb,
        "duration": max(100, min(60000, int(duration_ms))),
        "origin": "HyperLED-Wizard",
        "tan": tan,
    }


def build_led_blink_index_payload(
    blink_index: int,
    tan: int = 52,
) -> dict[str, Any]:
    """Build a HyperHDR single-LED hardware ``blink`` JSON-RPC payload.

    HyperHDR's ``HyperHdrInstance::setColor`` only accepts a single global
    ``ColorRgb`` (``ledColors[0]``), so passing a per-LED RGB array to ``color``
    lights the entire strip uniformly. Instead, HyperHDR exposes per-LED
    hardware highlighting via ``leddevice/identify`` with ``ledDeviceType:
    "blink"`` and ``params.blinkIndex`` (``LedDevice::rewriteLEDs`` zeros all
    other LEDs and lights only ``_blinkIndex``).

    Note: In ``LedDevice::blinking`` (``LedDevice.cpp:733``), HyperHDR checks
    ``if (params["blinkIndex"].toInt(-1) != -1)`` before calling
    ``identifyLed()``. Passing ``-1`` therefore falls through to ``identify()``
    (a no-op) instead of clearing ``_blinkIndex``. Passing ``-2`` enters
    ``identifyLed()`` and resets ``_blinkIndex = -1`` immediately.
    """
    idx = int(blink_index)
    wire_idx = -2 if idx < 0 else idx
    return {
        "command": "leddevice",
        "subcommand": "identify",
        "ledDeviceType": "blink",
        "params": {"blinkIndex": wire_idx},
        "tan": int(tan),
    }


def build_led_direction_chase_sequence(
    total_leds: int,
    start_index: int = 0,
    cycles: int = 3,
) -> list[tuple[int, float]]:
    """Build a ``(led_index, dwell_seconds)`` schedule highlighting LED #1 and strip direction.

    Holds steady on ``start_index`` (physical LED #1) for 0.85s so the user can
    spot the wire entry point, then walks step-by-step along the physical strip
    (``#2 -> #3 -> ...``) to show traversal direction, repeating ``cycles`` times.
    """
    count = max(1, min(1024, int(total_leds)))
    idx0 = int(start_index) % count
    num_cycles = max(1, min(6, int(cycles)))

    if count == 1:
        return [(idx0, 1.1) for _ in range(num_cycles)]

    chase_len = min(count, max(4, min(14, max(6, count // 7))))
    schedule: list[tuple[int, float]] = []
    for _ in range(num_cycles):
        schedule.append((idx0, 0.85))
        for step in range(1, chase_len):
            schedule.append(((idx0 + step) % count, 0.13))
    schedule.append((idx0, 0.65))
    return schedule


def build_led_direction_test_payload(
    total_leds: int,
    start_index: int = 0,
    duration_ms: int = 8000,
    tan: int = 52,
) -> dict[str, Any]:
    """Backwards-compatible payload builder returning HyperHDR's single-LED ``blink`` command."""
    _ = duration_ms
    count = max(1, min(1024, int(total_leds)))
    idx0 = int(start_index) % count
    return build_led_blink_index_payload(idx0, tan=tan)


def _split_host_and_port(raw_host: str, default_port: int) -> tuple[str, int]:
    """Split ``host`` or ``host:port`` (or ``[ipv6]:port``) into ``(host, port)``."""
    text = str(raw_host or "").strip()
    for prefix in ("http://", "https://", "udp://"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :]
    text = text.split("/", 1)[0].strip()
    if not text:
        return "", default_port

    if text.startswith("["):
        end_bracket = text.find("]")
        if end_bracket != -1:
            host_part = text[1:end_bracket].strip()
            rest = text[end_bracket + 1 :].strip()
            if rest.startswith(":"):
                try:
                    return host_part, int(rest[1:])
                except ValueError:
                    pass
            return host_part, default_port

    if text.count(":") == 1:
        host_part, port_part = text.rsplit(":", 1)
        try:
            parsed_port = int(port_part)
            if 1 <= parsed_port <= 65535:
                return host_part.strip(), parsed_port
        except ValueError:
            pass
    return text, default_port


def blink_wled_direct(
    raw_host: str,
    led_count_hint: int = 60,
    flashes: int = 3,
    timeout_s: float = 2.0,
) -> tuple[bool, str]:
    """Blink a WLED controller directly over LAN via its JSON API + DRGB UDP realtime port.

    HyperHDR's ``DriverNetWled`` does not override ``LedDevice::identify()``, so
    calling ``leddevice/identify`` with ``ledDeviceType: "wled"`` is a silent
    C++ no-op. Probing ``http://<host>/json`` and pulsing DRGB packets directly
    allows users to identify discovered WLED controllers even before saving them
    to HyperHDR, while cleanly restoring WLED's prior power/brightness state.
    """
    api_host, api_port = _split_host_and_port(raw_host, 80)
    if not api_host:
        return False, "Enter or scan a WLED hostname or IP address first"

    url_host = f"[{api_host}]" if ":" in api_host else api_host
    base_url = f"http://{url_host}:{api_port}"
    # Bypass system HTTP_PROXY environment variables so LAN WLED controllers
    # (192.168.x.x / .local / 127.0.0.1) are always contacted directly.
    direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    try:
        req = urllib.request.Request(
            f"{base_url}/json",
            headers={"Accept": "application/json"},
            method="GET",
        )
        with direct_opener.open(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return False, f"Could not reach WLED controller at {api_host}:{api_port} ({exc})"

    info = payload.get("info") if isinstance(payload, dict) else None
    state = payload.get("state") if isinstance(payload, dict) else None
    info_dict = info if isinstance(info, dict) else {}
    state_dict = state if isinstance(state, dict) else {}
    leds_info = info_dict.get("leds") if isinstance(info_dict.get("leds"), dict) else {}

    wled_count = int(leds_info.get("count") or 0)
    led_count = max(1, min(490, wled_count if wled_count > 0 else int(led_count_hint or 60)))
    udp_port = int(info_dict.get("udpport") or 21324)
    wled_name = str(info_dict.get("name") or api_host).strip()

    orig_on = bool(state_dict.get("on", True))
    orig_bri = int(state_dict.get("bri", 255) or 255)
    orig_live = bool(state_dict.get("live", False))

    def _put_state(body_obj: dict[str, Any]) -> None:
        raw_body = json.dumps(body_obj).encode("utf-8")
        put_req = urllib.request.Request(
            f"{base_url}/json/state",
            data=raw_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with direct_opener.open(put_req, timeout=timeout_s) as put_resp:
            put_resp.read()

    try:
        if not orig_on or orig_bri < 32:
            _put_state({"on": True, "bri": max(180, orig_bri)})
            time.sleep(0.06)

        addr_infos = socket.getaddrinfo(api_host, udp_port, type=socket.SOCK_DGRAM)
        if not addr_infos:
            return False, f"Could not resolve UDP address for {api_host}:{udp_port}"
        family, socktype, proto, _, sockaddr = addr_infos[0]

        # WLED DRGB protocol: byte 0 = 2 (DRGB), byte 1 = 2 (2-second realtime timeout)
        on_pkt = bytes([2, 2]) + bytes([0, 220, 255] * led_count)
        off_pkt = bytes([2, 2]) + bytes([0, 0, 0] * led_count)

        with socket.socket(family, socktype, proto) as udp_sock:
            for _ in range(max(1, min(6, int(flashes)))):
                udp_sock.sendto(on_pkt, sockaddr)
                time.sleep(0.03)
                udp_sock.sendto(on_pkt, sockaddr)
                time.sleep(0.21)
                udp_sock.sendto(off_pkt, sockaddr)
                time.sleep(0.03)
                udp_sock.sendto(off_pkt, sockaddr)
                time.sleep(0.16)
    except OSError as exc:
        return False, f"Failed sending WLED blink packets to {api_host}:{udp_port} ({exc})"
    finally:
        try:
            _put_state({"on": orig_on, "bri": orig_bri, "live": orig_live})
        except Exception:
            pass

    return True, f"Blinked WLED '{wled_name}' ({api_host}, {led_count} LEDs)"


def blink_ddp_or_udpraw_direct(
    driver_type: str,
    raw_host: str,
    port: int = 0,
    led_count_hint: int = 60,
    flashes: int = 3,
) -> tuple[bool, str]:
    """Send 3 direct UDP identify pulses to a DDP (port 4048) or UDP-Raw (port 5568) receiver."""
    clean_type = str(driver_type or "ddp").strip().lower()
    default_port = 4048 if clean_type == "ddp" else 5568
    host, parsed_port = _split_host_and_port(raw_host, int(port or default_port))
    target_port = int(port or parsed_port or default_port)
    if not host:
        return False, f"Enter a {clean_type.upper()} hostname or IP address first"

    led_count = max(1, min(480, int(led_count_hint or 60)))
    rgb_len = led_count * 3
    on_rgb = bytes([0, 220, 255] * led_count)
    off_rgb = bytes(rgb_len)

    if clean_type == "ddp":
        # DDP v1 header (10 bytes): flags1=0x41 (v1 + PUSH), flags2=0, type=1 (RGB), id=1,
        # 32-bit byte offset=0, 16-bit data length=rgb_len.
        hdr = bytes(
            [
                0x41,
                0x00,
                0x01,
                0x01,
                0x00,
                0x00,
                0x00,
                0x00,
                (rgb_len >> 8) & 0xFF,
                rgb_len & 0xFF,
            ]
        )
        on_pkt = hdr + on_rgb
        off_pkt = hdr + off_rgb
    else:
        on_pkt = on_rgb
        off_pkt = off_rgb

    try:
        addr_infos = socket.getaddrinfo(host, target_port, type=socket.SOCK_DGRAM)
        if not addr_infos:
            return False, f"Could not resolve {host}:{target_port}"
        family, socktype, proto, _, sockaddr = addr_infos[0]
        with socket.socket(family, socktype, proto) as udp_sock:
            for _ in range(max(1, min(6, int(flashes)))):
                udp_sock.sendto(on_pkt, sockaddr)
                time.sleep(0.24)
                udp_sock.sendto(off_pkt, sockaddr)
                time.sleep(0.18)
    except OSError as exc:
        return False, f"Failed sending {clean_type.upper()} blink packets to {host}:{target_port} ({exc})"

    return True, f"Sent 3 blink pulses to {clean_type.upper()} ({host}:{target_port})"


def extract_driver_schemas(getschema_info: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract normalized LED driver schema descriptors from HyperHDR ``config/getschema``."""
    popular_by_type = {item["type"]: item for item in POPULAR_LED_CONTROLLERS}
    results: list[dict[str, Any]] = []
    seen_types: set[str] = set()

    # Always include curated controllers first in deterministic UX order.
    for item in POPULAR_LED_CONTROLLERS:
        seen_types.add(item["type"])
        results.append(
            {
                "type": item["type"],
                "label": item["label"],
                "category": item["category"],
                "supports_discover": item["supports_discover"],
                "supports_identify": item["supports_identify"],
                "defaults": dict(item["defaults"]),
                "fields": [],
            }
        )

    if not isinstance(getschema_info, dict):
        return results

    props = getschema_info.get("properties")
    if not isinstance(props, dict):
        return results

    alldevices = props.get("alldevices")
    if not isinstance(alldevices, dict):
        return results

    by_type_index = {r["type"]: r for r in results}

    for drv_type, raw_schema in sorted(alldevices.items()):
        if not isinstance(drv_type, str) or not isinstance(raw_schema, dict):
            continue
        clean_type = drv_type.strip()
        if not clean_type:
            continue

        drv_props = raw_schema.get("properties")
        fields: list[dict[str, Any]] = []
        defaults: dict[str, Any] = {"type": clean_type, "colorOrder": "rgb"}

        if isinstance(drv_props, dict):
            ordered_items = sorted(
                drv_props.items(),
                key=lambda kv: (
                    kv[1].get("propertyOrder", 9999)
                    if isinstance(kv[1], dict)
                    else 9999,
                    kv[0],
                ),
            )
            for field_key, fschema in ordered_items:
                if field_key in ("type", "currentLedCount") or not isinstance(fschema, dict):
                    continue
                ftype = str(fschema.get("type") or "string")
                default_val = fschema.get("default")
                if default_val is not None:
                    defaults[field_key] = default_val
                enum_vals = fschema.get("enum") if isinstance(fschema.get("enum"), list) else None
                fields.append(
                    {
                        "key": field_key,
                        "title": str(fschema.get("title") or field_key),
                        "type": ftype,
                        "default": default_val,
                        "enum": enum_vals,
                        "minimum": fschema.get("minimum"),
                        "maximum": fschema.get("maximum"),
                    }
                )

        if clean_type in by_type_index:
            entry = by_type_index[clean_type]
            entry["fields"] = fields
            entry["defaults"] = {**defaults, **popular_by_type[clean_type]["defaults"]}
        elif clean_type not in seen_types:
            seen_types.add(clean_type)
            raw_group = str(raw_schema.get("group") or "").lower()
            if "net" in raw_group:
                category = "network"
            elif "serial" in raw_group or "usb" in raw_group:
                category = "serial"
            else:
                category = "other"
            title = str(raw_schema.get("title") or clean_type)
            results.append(
                {
                    "type": clean_type,
                    "label": f"{title} ({clean_type})" if title.lower() != clean_type.lower() else clean_type,
                    "category": category,
                    "supports_discover": True,
                    "supports_identify": clean_type != "file",
                    "defaults": defaults,
                    "fields": fields,
                }
            )

    return results


def normalize_discovered_devices(
    driver_type: str,
    discover_info: dict[str, Any] | None,
) -> list[dict[str, str]]:
    """Normalize ``leddevice/discover`` responses across WLED, Serial, Hue, and mDNS drivers."""
    if not isinstance(discover_info, dict):
        return []
    raw_list = discover_info.get("devices")
    if not isinstance(raw_list, list):
        return []

    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        value = str(
            item.get("value")
            or item.get("systemLocation")
            or item.get("hostname")
            or item.get("ip")
            or item.get("id")
            or ""
        ).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        label = str(
            item.get("name")
            or item.get("hostname")
            or item.get("description")
            or value
        ).strip()
        if value not in label:
            label = f"{label} ({value})"
        normalized.append(
            {
                "driver": driver_type,
                "value": value,
                "label": label,
            }
        )
    return normalized
