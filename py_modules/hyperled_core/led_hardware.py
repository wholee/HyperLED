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
import re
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

# Curated allowlist of LED strip, panel, and legacy controllers that are compiled into
# HyperLED's headless HyperHDR build and fully configurable end-to-end via scalar fields
# (excluding Raspberry Pi GPIO/SPI drivers and multi-bulb drivers that require retired
# `:8090` WebUI pairing/array wizards).
POPULAR_LED_CONTROLLERS: tuple[dict[str, Any], ...] = (
    {
        "type": "wled",
        "label": "WLED (Network Wi-Fi / Ethernet)",
        "category": "network",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "wled",
            "host": "",
            "port": 19446,
            "colorOrder": "rgb",
            "brightnessMax": True,
            "brightnessMaxLevel": 255,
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
            "espHandshake": False,
            "forceSerialDetection": False,
            "enable_ice_rgbw": False,
            "ice_white_mixer_threshold": 0,
            "ice_white_led_intensity": 1.8,
            "ice_white_temperatur_red": 1,
            "ice_white_temperatur_green": 1,
            "ice_white_temperatur_blue": 1,
            "white_channel_calibration": False,
            "white_channel_limit": 100,
            "white_channel_red": 255,
            "white_channel_green": 255,
            "white_channel_blue": 255,
            "lightberry_apa102_mode": False,
            "maxRetry": 0,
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
            "rgbw": False,
            "enable_ice_rgbw": False,
            "ice_white_mixer_threshold": 0,
            "ice_white_led_intensity": 1.8,
            "ice_white_temperatur_red": 1,
            "ice_white_temperatur_green": 1,
            "ice_white_temperatur_blue": 1,
            "white_algorithm": "hyperserial_cold_white",
            "white_channel_limit": 100,
            "white_channel_red": 255,
            "white_channel_green": 255,
            "white_channel_blue": 255,
        },
    },
    {
        "type": "hyperk",
        "label": "Hyperk (Network Wi-Fi / ESP)",
        "category": "network",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "hyperk",
            "host": "",
            "port": 4048,
            "colorOrder": "rgb",
            "rgbw": False,
            "brightnessMax": True,
            "brightnessMaxLevel": 255,
            "restoreOriginalState": False,
            "maxRetry": 60,
            "enable_ice_rgbw": False,
            "ice_white_mixer_threshold": 0,
            "ice_white_led_intensity": 1.8,
            "ice_white_temperatur_red": 1,
            "ice_white_temperatur_green": 1,
            "ice_white_temperatur_blue": 1,
            "white_algorithm": "hyperserial_cold_white",
            "white_channel_limit": 100,
            "white_channel_red": 255,
            "white_channel_green": 255,
            "white_channel_blue": 255,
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
            "delayAfterConnect": 250,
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
            "delayAfterConnect": 250,
            "colorOrder": "rgb",
        },
    },
    {
        "type": "tpm2net",
        "label": "TPM2.net (Network UDP)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {
            "type": "tpm2net",
            "host": "",
            "port": 50200,
            "max-packet": 170,
            "colorOrder": "rgb",
        },
        "fields": [
            {"key": "host", "title": "Controller Hostname or IP", "type": "string", "default": ""},
            {"key": "port", "title": "Port", "type": "integer", "default": 50200},
            {"key": "max-packet", "title": "Max Packet LEDs", "type": "integer", "default": 170},
        ],
    },
    {
        "type": "udpe131",
        "label": "E1.31 / sACN (Network UDP)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {
            "type": "udpe131",
            "host": "",
            "port": 5568,
            "universe": 1,
            "disableSplitting": False,
            "colorOrder": "rgb",
        },
        "fields": [
            {"key": "host", "title": "Target IP Address", "type": "string", "default": ""},
            {"key": "port", "title": "Port", "type": "integer", "default": 5568},
            {"key": "universe", "title": "DMX / sACN Universe", "type": "integer", "default": 1},
            {"key": "disableSplitting", "title": "Prevent Splitting Pixels Across Universes", "type": "boolean", "default": False},
            {"key": "cid", "title": "Component Identifier (CID)", "type": "string", "default": ""},
        ],
    },
    {
        "type": "udpartnet",
        "label": "Art-Net (Network UDP DMX)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {
            "type": "udpartnet",
            "host": "",
            "port": 6454,
            "universe": 1,
            "channelsPerFixture": 3,
            "disableSplitting": False,
            "enable_ice_rgbw": False,
            "ice_white_mixer_threshold": 0,
            "ice_white_led_intensity": 1.8,
            "ice_white_temperatur_red": 1,
            "ice_white_temperatur_green": 1,
            "ice_white_temperatur_blue": 1,
            "colorOrder": "rgb",
        },
        "fields": [
            {"key": "host", "title": "Target IP Address", "type": "string", "default": ""},
            {"key": "port", "title": "Port", "type": "integer", "default": 6454},
            {"key": "universe", "title": "DMX / sACN Universe", "type": "integer", "default": 1},
            {"key": "channelsPerFixture", "title": "Channels per Fixture", "type": "integer", "default": 3},
            {"key": "disableSplitting", "title": "Prevent Splitting Pixels Across Universes", "type": "boolean", "default": False},
        ],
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
            "delayAfterConnect": 1500,
            "colorOrder": "bgr",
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
            "hardwareLedCount": 1,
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
            "hardwareLedCount": 1,
            "host": "",
            "colorOrder": "rgb",
        },
    },
    {
        "type": "atmo",
        "label": "AtmoLight (USB Serial)",
        "category": "serial",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "atmo",
            "output": "auto",
            "rate": 1000000,
            "delayAfterConnect": 250,
            "colorOrder": "rgb",
        },
    },
    {
        "type": "dmx",
        "label": "DMX (USB Serial)",
        "category": "other",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "dmx",
            "dmxtype": "raw",
            "output": "ttyUSB0",
            "rate": 250000,
            "delayAfterConnect": 250,
            "colorOrder": "rgb",
        },
        "fields": [
            {"key": "dmxtype", "title": "DMX Device Type", "type": "string", "default": "raw", "enum": ["raw", "McCrypt"]},
            {"key": "output", "title": "Serial / Output Device Path", "type": "string", "default": "ttyUSB0"},
            {"key": "rate", "title": "Baud / Clock Rate", "type": "integer", "default": 250000},
            {"key": "delayAfterConnect", "title": "Delay After Connect (ms)", "type": "integer", "default": 250},
        ],
    },
    {
        "type": "sedu",
        "label": "SEDU-Board (USB Serial)",
        "category": "serial",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "sedu",
            "output": "auto",
            "rate": 1000000,
            "delayAfterConnect": 250,
            "colorOrder": "rgb",
        },
    },
    {
        "type": "fadecandy",
        "label": "FadeCandy (OPC Network)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {
            "type": "fadecandy",
            "output": "127.0.0.1",
            "port": 7890,
            "setFcConfig": False,
            "manualLed": False,
            "ledOn": False,
            "interpolation": False,
            "dither": False,
            "gamma": 1,
            "whitepoint": [255, 255, 255],
            "colorOrder": "rgb",
        },
        "fields": [
            {"key": "output", "title": "Target IP Address", "type": "string", "default": "127.0.0.1"},
            {"key": "port", "title": "Port", "type": "number", "default": 7890},
            {"key": "gamma", "title": "Gamma", "type": "number", "default": 1},
            {"key": "interpolation", "title": "Keyframe Interpolation", "type": "boolean", "default": False},
            {"key": "dither", "title": "Temporal Dithering", "type": "boolean", "default": False},
            {"key": "setFcConfig", "title": "Send FadeCandy Config", "type": "boolean", "default": False},
        ],
    },
    {
        "type": "atmoorb",
        "label": "AtmoOrb (Network Multicast)",
        "category": "other",
        "supports_discover": True,
        "supports_identify": True,
        "defaults": {
            "type": "atmoorb",
            "orbIds": "",
            "useOrbSmoothing": True,
            "output": "239.255.255.250",
            "port": 49692,
            "colorOrder": "rgb",
        },
        "fields": [
            {"key": "orbIds", "title": "Orb IDs (Comma-Separated)", "type": "string", "default": ""},
            {"key": "output", "title": "Multicast Group IP", "type": "string", "default": "239.255.255.250"},
            {"key": "port", "title": "Port", "type": "integer", "default": 49692},
            {"key": "useOrbSmoothing", "title": "Use Orb Smoothing", "type": "boolean", "default": True},
        ],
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
            "printTimeStamp": True,
            "infiniteColorEngine": False,
            "enable_ice_rgbw": False,
            "ice_white_mixer_threshold": 0,
            "ice_white_led_intensity": 1.8,
            "ice_white_temperatur_red": 1,
            "ice_white_temperatur_green": 1,
            "ice_white_temperatur_blue": 1,
            "colorOrder": "rgb",
        },
    },
)

# Legacy scalar-configurable USB-HID / daemon drivers that are omitted from HyperLED's
# default headless AppImage (`ENABLE_DEV_USBHID=OFF`, `ENABLE_DEV_TINKERFORGE=OFF`),
# but automatically surfaced if a custom/system HyperHDR binary compiles them in.
OPTIONAL_LEGACY_LED_CONTROLLERS: tuple[dict[str, Any], ...] = (
    {
        "type": "lightpack",
        "label": "Lightpack (USB HID)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {"type": "lightpack", "serial": "", "colorOrder": "rgb"},
    },
    {
        "type": "paintpack",
        "label": "Paintpack (USB HID)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {"type": "paintpack", "VID": "0x2341", "PID": "0x8036", "delayAfterConnect": 0, "colorOrder": "rgb"},
    },
    {
        "type": "rawhid",
        "label": "RawHID (USB HID)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {"type": "rawhid", "VID": "0x2341", "PID": "0x8036", "delayAfterConnect": 0, "colorOrder": "rgb"},
    },
    {
        "type": "tinkerforge",
        "label": "Tinkerforge (LED Strip Bricklet)",
        "category": "other",
        "supports_discover": False,
        "supports_identify": True,
        "defaults": {"type": "tinkerforge", "output": "127.0.0.1", "port": 4223, "uid": "", "rate": 20, "colorOrder": "rgb"},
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
    """Send 3 direct UDP identify pulses to a DDP/Hyperk (port 4048) or UDP-Raw (port 5568) receiver."""
    clean_type = str(driver_type or "ddp").strip().lower()
    is_ddp_proto = clean_type in ("ddp", "hyperk")
    default_port = 4048 if is_ddp_proto else 5568
    host, parsed_port = _split_host_and_port(raw_host, int(port or default_port))
    target_port = int(port or parsed_port or default_port)
    if not host:
        return False, f"Enter a {clean_type.upper()} hostname or IP address first"

    led_count = max(1, min(480, int(led_count_hint or 60)))
    rgb_len = led_count * 3
    on_rgb = bytes([0, 220, 255] * led_count)
    off_rgb = bytes(rgb_len)

    if is_ddp_proto:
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


# Human-readable labels for all additional compiled HyperHDR LED controller drivers.
# HyperHDR's `config/getschema` sets `"title": "edt_dev_spec_header_title"` (an
# untranslated WebUI localization key meaning "Specific settings") on every entry
# in `properties.alldevices`, so driver labels cannot rely on `raw_schema["title"]`.
HYPERHDR_DRIVER_LABELS: dict[str, str] = {
    "apa102": "APA102 (SPI)",
    "apa104": "APA104 (SPI)",
    "atmo": "AtmoLight (USB Serial)",
    "atmoorb": "AtmoOrb (Network Multicast)",
    "dmx": "DMX (USB Serial)",
    "fadecandy": "FadeCandy (OPC Network)",
    "hd108": "HD108 (SPI)",
    "home_assistant": "Home Assistant (REST API)",
    "hyperk": "Hyperk (Network Wi-Fi / ESP)",
    "hyperspi": "HyperSPI (SPI Bridge)",
    "lifx": "LIFX (Network Smart Lights)",
    "lightpack": "Lightpack (USB HID)",
    "lpd6803": "LPD6803 (SPI)",
    "lpd8806": "LPD8806 (SPI)",
    "p9813": "P9813 (SPI)",
    "paintpack": "Paintpack (USB HID)",
    "philipshue": "Philips Hue (Entertainment / Classic)",
    "philipshuev2": "Philips Hue V2 (Entertainment API)",
    "piblaster": "Pi-Blaster (GPIO PWM)",
    "rawhid": "RawHID (USB HID)",
    "rpi_pio": "Raspberry Pi PIO (WS2812)",
    "sedu": "SEDU-Board (USB Serial)",
    "sk6812spi": "SK6812 (SPI)",
    "sk6822spi": "SK6822 (SPI)",
    "sk9822": "SK9822 (SPI)",
    "tinkerforge": "Tinkerforge (LED Strip Bricklet)",
    "tpm2net": "TPM2.net (Network UDP)",
    "udpartnet": "Art-Net (Network UDP DMX)",
    "udpe131": "E1.31 / sACN (Network UDP)",
    "udph801": "H801 (Network Wi-Fi)",
    "wiz": "WiZ (Network Smart Lights)",
    "ws2801": "WS2801 (SPI)",
    "ws2812spi": "WS2812 (SPI)",
    "ws281x": "WS281x (Raspberry Pi PWM / DMA)",
    "yeelight": "Yeelight (Network Smart Lights)",
    "zigbee2mqtt": "Zigbee2MQTT (Network Lights)",
}

# Human-readable English labels for HyperHDR's untranslated `edt_*` / schema i18n field keys.
HYPERHDR_SCHEMA_I18N_TITLES: dict[str, str] = {
    "edt_conf_color_brightness_title": "Brightness (%)",
    "edt_conf_color_channelAdjustment_header_title": "Infinite Color Engine",
    "edt_conf_smooth_type_title": "SPI Bridge Type",
    "edt_dev_auth_key_title": "Auth Token / Access Key",
    "edt_dev_general_colorOrder_title": "RGB Byte Order",
    "edt_dev_general_hardwareLedCount_title": "Hardware LED Count",
    "edt_dev_general_rewriteTime_title": "Refresh Time (ms)",
    "edt_dev_max_retry": "Max Connection Retries",
    "edt_dev_spec_FCledToOn_title": "FadeCandy Status LED On",
    "edt_dev_spec_FCmanualControl_title": "FadeCandy Manual LED Control",
    "edt_dev_spec_FCsetConfig_title": "Send FadeCandy Config",
    "edt_dev_spec_LBap102Mode_title": "Lightberry APA102 Mode",
    "edt_dev_spec_PBFiFo_title": "Pi-Blaster FIFO Path",
    "edt_dev_spec_awa_mode_title": "HyperHDR AWA Protocol Integrity",
    "edt_dev_spec_baudrate_title": "Baud / Clock Rate",
    "edt_dev_spec_brightnessFactor_title": "Brightness Factor",
    "edt_dev_spec_brightnessMax_title": "Maximum Brightness",
    "edt_dev_spec_brightnessMin_title": "Minimum Brightness",
    "edt_dev_spec_brightnessThreshold_title": "Brightness Threshold",
    "edt_dev_spec_chanperfixture_title": "Channels per Fixture",
    "edt_dev_spec_cid_title": "Component Identifier (CID)",
    "edt_dev_spec_clientKey_title": "Entertainment Client Key",
    "edt_dev_spec_constantBrightness_title": "Constant Brightness",
    "edt_dev_spec_convertToLinearRgb_title": "Convert to Linear RGB",
    "edt_dev_spec_debugLevel_title": "Debug Level",
    "edt_dev_spec_delayAfterConnect_title": "Delay After Connect (ms)",
    "edt_dev_spec_dithering_title": "Temporal Dithering",
    "edt_dev_spec_dmaNumber_title": "DMA Channel",
    "edt_dev_spec_entertainmentConfigurationId_title": "Entertainment Configuration ID",
    "edt_dev_spec_forceSerialDetection": "Force Serial Port Detection",
    "edt_dev_spec_gamma_title": "Gamma",
    "edt_dev_spec_globalBrightnessControlMaxLevel_title": "Global Brightness Max Level",
    "edt_dev_spec_globalBrightnessControlThreshold_title": "Global Brightness Threshold",
    "edt_dev_spec_gpioMap_title": "GPIO Map",
    "edt_dev_spec_gpioNumber_title": "GPIO Pin Number",
    "edt_dev_spec_groupId_title": "Group ID",
    "edt_dev_spec_interpolation_title": "Keyframe Interpolation",
    "edt_dev_spec_intervall_title": "Update Interval (ms)",
    "edt_dev_spec_invert_title": "Invert Data Signal",
    "edt_dev_spec_ledType_title": "DMX Device Type",
    "edt_dev_spec_lightid_title": "Light IDs",
    "edt_dev_spec_lights_title": "Lights",
    "edt_dev_spec_maxPacket_title": "Max Packet LEDs",
    "edt_dev_spec_maximumLedCount_title": "Maximum LED Count",
    "edt_dev_spec_multicastGroup_title": "Multicast Group IP",
    "edt_dev_spec_networkDevicePort_title": "Network Port",
    "edt_dev_spec_orbIds_title": "Orb IDs (Comma-Separated)",
    "edt_dev_spec_order_left_right_title": "Panel Order (Left / Right)",
    "edt_dev_spec_order_top_down_title": "Panel Order (Top / Bottom)",
    "edt_dev_spec_outputPath_title": "Serial / Output Device Path",
    "edt_dev_spec_panel_start_position": "Panel Start Position",
    "edt_dev_spec_panelorganisation_title": "Panel Organization",
    "edt_dev_spec_pid_title": "USB Product ID (PID)",
    "edt_dev_spec_port_title": "Port",
    "edt_dev_spec_printTimeStamp_title": "Print Timestamp",
    "edt_dev_spec_pwmChannel_title": "PWM Channel",
    "edt_dev_spec_restoreOriginalState_title": "Restore State When Stopped",
    "edt_dev_spec_serial_title": "Device Serial Number",
    "edt_dev_spec_spipath_title": "SPI Device Path",
    "edt_dev_spec_sslHSTimeoutMax_title": "SSL Handshake Max Timeout (ms)",
    "edt_dev_spec_sslHSTimeoutMin_title": "SSL Handshake Min Timeout (ms)",
    "edt_dev_spec_switchOffOnBlack_title": "Switch Off on Black",
    "edt_dev_spec_switchOffOnbelowMinBrightness_title": "Switch Off Below Minimum Brightness",
    "edt_dev_spec_targetIpHost_title": "Controller Hostname or IP",
    "edt_dev_spec_targetIp_title": "Target IP Address",
    "edt_dev_spec_transeffect_title": "Transition Effect",
    "edt_dev_spec_transistionTimeExtra_title": "Extra Darkness Transition Time (ms)",
    "edt_dev_spec_transistionTime_title": "Transition Time (ms)",
    "edt_dev_spec_uid_title": "Bricklet UID",
    "edt_dev_spec_universe_title": "DMX / sACN Universe",
    "edt_dev_spec_useEntertainmentAPIV2_title": "Use Hue Entertainment API v2",
    "edt_dev_spec_useEntertainmentAPI_title": "Use Hue Entertainment API",
    "edt_dev_spec_useOrbSmoothing_title": "Use Orb Smoothing",
    "edt_dev_spec_useRgbwProtocol_title": "Enable RGBW Protocol",
    "edt_dev_spec_username_title": "Username / App Key",
    "edt_dev_spec_verbose_title": "Verbose Logging",
    "edt_dev_spec_vid_title": "USB Vendor ID (VID)",
    "edt_dev_spec_whiteLedAlgor_title": "White Channel Algorithm",
    "edt_dev_spec_whitepoint_title": "Whitepoint",
    "edt_enable_ice_rgbw": "Enable Infinite Color Engine RGBW",
    "edt_ice_white_led_intensity": "ICE White LED Intensity",
    "edt_ice_white_mixer_threshold": "ICE White Mixer Threshold",
    "edt_ice_white_temperatur_b": "ICE White Temperature (Blue)",
    "edt_ice_white_temperatur_g": "ICE White Temperature (Green)",
    "edt_ice_white_temperatur_r": "ICE White Temperature (Red)",
    "edt_prevent_pixel_data_splitting_across_universes": "Prevent Splitting Pixels Across Universes",
    "edt_rgbw_calibration_blue": "RGBW White Calibration (Blue)",
    "edt_rgbw_calibration_enable": "Enable RGBW White Channel Calibration",
    "edt_rgbw_calibration_green": "RGBW White Calibration (Green)",
    "edt_rgbw_calibration_limit": "RGBW White Channel Limit",
    "edt_rgbw_calibration_red": "RGBW White Calibration (Red)",
    "edt_serial_espHandshake": "ESP Serial Handshake",
    "hyperkBrightnessOverride": "Override Hyperk Brightness",
    "hyperkCustomBrightnessLevel": "Hyperk Brightness Level",
    "onBlackTimeToPowerOff": "Black Timeout Before Power Off (ms)",
    "onBlackTimeToPowerOn": "Signal Hold Before Power On (ms)",
    "wiz_home_assistant_api_title": "Home Assistant URL",
    "wledBrightnessOverride": "Override WLED Brightness",
    "wledCustomBrightnessLevel": "WLED Brightness Level",
}

_UPPERCASE_TOKENS = frozenset(
    {
        "api",
        "awa",
        "cid",
        "ddp",
        "dma",
        "dmx",
        "esp",
        "gpio",
        "hid",
        "ice",
        "id",
        "ids",
        "ip",
        "led",
        "leds",
        "pid",
        "pio",
        "pwm",
        "rgb",
        "rgbw",
        "rpi",
        "spi",
        "ssl",
        "tcp",
        "tpm2",
        "udp",
        "uid",
        "url",
        "usb",
        "vid",
        "wled",
    }
)


def _is_hyperhdr_i18n_key(raw: str) -> bool:
    """Return True if ``raw`` looks like an untranslated HyperHDR localization token."""
    text = raw.strip()
    if not text:
        return True
    lower = text.lower()
    if lower == "edt_dev_spec_header_title" or lower.startswith(("edt_", "wiz_")) or lower.endswith("_title"):
        return True
    # Single-word snake_case or camelCase identifier (e.g. `wledBrightnessOverride`)
    if " " not in text and ("_" in text or any(c.isupper() for c in text[1:])):
        return True
    return False


def _humanize_identifier(raw: str) -> str:
    """Turn a schema key or driver slug (e.g. ``homeAssistantHost``, ``rpi_pio``) into clean words."""
    cleaned = re.sub(r"^(?:edt_dev_spec_|edt_dev_general_|edt_dev_|edt_conf_|wiz_)", "", raw.strip())
    cleaned = re.sub(r"_title$", "", cleaned)
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", cleaned)
    tokens = [tok for tok in re.split(r"[_\-\s]+", spaced) if tok]
    if not tokens:
        return raw.strip()
    out: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low in _UPPERCASE_TOKENS:
            out.append(low.upper())
        elif tok.isupper() and len(tok) > 1:
            out.append(tok)
        else:
            out.append(tok[0].upper() + tok[1:])
    return " ".join(out)


def resolve_driver_label(driver_type: str, raw_title: Any = None) -> str:
    """Resolve a human-readable display label for a HyperHDR ``alldevices`` driver."""
    clean_type = str(driver_type or "").strip()
    if not clean_type:
        return ""
    lower = clean_type.lower()
    for item in POPULAR_LED_CONTROLLERS:
        if item["type"] == lower:
            return item["label"]
    curated = HYPERHDR_DRIVER_LABELS.get(lower)
    if curated:
        return curated
    title = str(raw_title or "").strip()
    if title and not _is_hyperhdr_i18n_key(title):
        return f"{title} ({clean_type})" if title.lower() != clean_type.lower() else title
    human = _humanize_identifier(clean_type)
    return f"{human} ({clean_type})" if human.lower() != clean_type.lower() else human


def resolve_field_title(field_key: str, raw_title: Any = None) -> str:
    """Resolve a human-readable form label for a HyperHDR driver schema property."""
    title = str(raw_title or "").strip()
    if title in HYPERHDR_SCHEMA_I18N_TITLES:
        return HYPERHDR_SCHEMA_I18N_TITLES[title]
    if title and not _is_hyperhdr_i18n_key(title):
        return title
    if field_key in HYPERHDR_SCHEMA_I18N_TITLES:
        return HYPERHDR_SCHEMA_I18N_TITLES[field_key]
    return _humanize_identifier(field_key or title)


def extract_driver_schemas(
    getschema_info: dict[str, Any] | None,
    available_types: set[str] | frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """Extract normalized descriptors for HyperLED's supported LED controller drivers.

    Filters the Controller Type catalog to ``POPULAR_LED_CONTROLLERS`` (plus
    ``OPTIONAL_LEGACY_LED_CONTROLLERS`` when ``available_types`` from
    ``serverinfo.ledDevices.available`` reports them compiled into HyperHDR),
    enriching defaults and field definitions from ``config/getschema`` without
    exposing unusable Raspberry Pi GPIO/SPI drivers or multi-bulb drivers that
    require retired ``:8090`` WebUI array wizards.
    """
    compiled_set = (
        {str(t).strip().lower() for t in available_types if str(t).strip()}
        if available_types is not None
        else None
    )

    catalog: list[dict[str, Any]] = []
    file_item: dict[str, Any] | None = None
    for item in POPULAR_LED_CONTROLLERS:
        if compiled_set is not None and item["type"] not in compiled_set and item["type"] != "file":
            continue
        if item["type"] == "file":
            file_item = item
        else:
            catalog.append(item)

    if compiled_set is not None:
        for item in OPTIONAL_LEGACY_LED_CONTROLLERS:
            if item["type"] in compiled_set:
                catalog.append(item)

    if file_item is not None:
        catalog.append(file_item)

    catalog_by_type = {item["type"]: item for item in catalog}
    results: list[dict[str, Any]] = [
        {
            "type": item["type"],
            "label": item["label"],
            "category": item["category"],
            "supports_discover": item["supports_discover"],
            "supports_identify": item["supports_identify"],
            "defaults": dict(item["defaults"]),
            "fields": [dict(f) for f in item.get("fields", [])],
        }
        for item in catalog
    ]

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
        if clean_type not in by_type_index:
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
                # Skip complex JSON array/object properties in simple dynamic form inputs
                # so saving never overwrites array/object defaults with coerced strings.
                if ftype in ("array", "object"):
                    continue
                enum_vals = fschema.get("enum") if isinstance(fschema.get("enum"), list) else None
                fields.append(
                    {
                        "key": field_key,
                        "title": resolve_field_title(field_key, fschema.get("title")),
                        "type": ftype,
                        "default": default_val,
                        "enum": enum_vals,
                        "minimum": fschema.get("minimum"),
                        "maximum": fschema.get("maximum"),
                    }
                )

        entry = by_type_index[clean_type]
        if fields:
            entry["fields"] = fields
        entry["defaults"] = {**defaults, **catalog_by_type[clean_type]["defaults"]}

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
