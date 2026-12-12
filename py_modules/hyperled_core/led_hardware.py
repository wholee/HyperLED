"""Headless HyperHDR LED controller discovery, schema normalization, and wizard helpers.

Provides pure-stdlib helpers and JSON-RPC payload builders for configuring
HyperHDR's ``device`` and ``leds`` sections over loopback ``:19444`` without
needing HyperHDR's legacy ``:8090`` Web UI:

- **Guided controller metadata & schema introspection** (``config/getschema``)
- **Hardware auto-discovery & blink/identify** (``leddevice/discover``,
  ``leddevice/getProperties``, ``leddevice/identify``)
- **Permutation-invariant 2-click RGB byte-order solver** (``colorOrder``)
- **Physical LED #1 + wiring-direction test pattern** (per-LED ``color`` array)
"""

from __future__ import annotations

from typing import Any


ALLOWED_COLOR_ORDERS = ("rgb", "rbg", "grb", "gbr", "brg", "bgr")
WIZARD_PRIORITY = 50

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
        "supports_identify": False,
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
        "supports_identify": False,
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
        "supports_identify": False,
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
        "supports_identify": False,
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
        "supports_identify": False,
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
        "supports_identify": False,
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
        "supports_identify": False,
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
    already active on the HyperHDR ``LedDevice`` when the priority-50 Red
    ``[255, 0, 0]`` and Green ``[0, 255, 0]`` test colors were emitted, so
    re-running the wizard when ``current_order != "rgb"`` remains 100% accurate.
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
        "white": [255, 255, 255],
    }
    rgb = color_map.get(clean)
    if rgb is None:
        raise ValueError(f"Unsupported RGB wizard stage: {stage}")
    return {
        "command": "color",
        "priority": WIZARD_PRIORITY,
        "color": rgb,
        "duration": max(1000, min(60000, int(duration_ms))),
        "origin": "HyperLED-Wizard",
        "tan": tan,
    }


def build_led_direction_test_payload(
    total_leds: int,
    start_index: int = 0,
    duration_ms: int = 8000,
    tan: int = 52,
) -> dict[str, Any]:
    """Build a per-LED ``color`` JSON-RPC payload highlighting LED #1 and direction.

    Lights ``start_index`` (LED #1 by default) in bright White ``[255, 255, 255]``,
    followed by a 3-LED Cyan gradient tail ``#2 -> #3 -> #4`` showing the physical
    strip traversal direction while dimming all other LEDs to black.
    """
    count = max(1, min(1024, int(total_leds)))
    idx0 = int(start_index) % count
    flat_rgb = [0] * (count * 3)

    def _set_led(idx: int, r: int, g: int, b: int) -> None:
        base = (idx % count) * 3
        flat_rgb[base] = r
        flat_rgb[base + 1] = g
        flat_rgb[base + 2] = b

    # Tail first so LED #1 always wins on tiny 1-3 LED test strips.
    if count >= 4:
        _set_led(idx0 + 3, 0, 70, 180)
    if count >= 3:
        _set_led(idx0 + 2, 0, 140, 230)
    if count >= 2:
        _set_led(idx0 + 1, 0, 215, 255)
    _set_led(idx0, 255, 255, 255)

    return {
        "command": "color",
        "priority": WIZARD_PRIORITY,
        "color": flat_rgb,
        "duration": max(1000, min(60000, int(duration_ms))),
        "origin": "HyperLED-LayoutTest",
        "tan": tan,
    }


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
                    "supports_identify": False,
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
