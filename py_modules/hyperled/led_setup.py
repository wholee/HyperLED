"""Native LED Hardware discovery, 2D perimeter layout, and RGB wizard mixin.

``LedSetupMixin`` is composed into ``Plugin`` in ``main.py`` and wraps
``hyperled_core`` so both the SteamOS Gaming Mode ``LED Hardware`` tab and the
Desktop/Browser Local Web UI can configure physical LED controllers and 2D
perimeter layouts directly over HyperHDR's loopback JSON-RPC (``:19444``)
without needing HyperHDR's retired ``:8090`` WebServer.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import stat
import struct
import time
import zlib
from pathlib import Path
from typing import Any


from hyperled_core import (
    DEFAULT_LAYOUT_PARAMS,
    NATIVE_HYPERHDR_IDENTIFY_DRIVERS,
    OPTIONAL_LEGACY_LED_CONTROLLERS,
    POPULAR_LED_CONTROLLERS,
    WIZARD_PRIORITY,
    blink_ddp_or_udpraw_direct,
    blink_wled_direct,
    build_led_blink_index_payload,
    build_led_direction_chase_sequence,
    build_rgb_wizard_color_payload,
    extract_driver_schemas,
    generate_led_layout,
    normalize_color_order,
    normalize_discovered_devices,
    normalize_layout_params,
    resolve_driver_label,
    resolve_rgb_byte_order,
    sanitize_hyperhdr_leds_array,
)


class LedSetupMixin:
    """Mixin exposing headless LED controller setup, layout builder, and RGB wizard RPCs."""

    async def _cancel_led_test_task(self) -> None:
        """Cancel any active async LED direction chase or single-LED blink task."""
        task: asyncio.Task | None = getattr(self, "_led_test_task", None)
        self._led_test_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=1.5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    def _led_layout_file(self):
        return self.settings_dir / "led_layout.json"

    def _load_saved_layout_params(self, existing_led_count: int = 0) -> dict[str, Any]:
        """Load saved 2D layout parameters from ``led_layout.json``, or infer defaults."""
        path = self._led_layout_file()
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return normalize_layout_params(raw)
            except Exception as e:
                self.host.logger.warning(f"[HyperLED] Failed reading {path}: {e}")

        if existing_led_count > 1:
            # Distribute an existing HyperHDR LED count across a 16:9 perimeter
            # so users with pre-existing DB configs start close to their strip size.
            horiz = max(1, round(existing_led_count * (16.0 / 50.0)))
            rem = max(0, existing_led_count - 2 * horiz)
            vert_left = rem // 2
            vert_right = rem - vert_left
            return normalize_layout_params(
                {
                    **DEFAULT_LAYOUT_PARAMS,
                    "top": horiz,
                    "bottom": horiz,
                    "left": vert_left,
                    "right": vert_right,
                }
            )
        return normalize_layout_params(DEFAULT_LAYOUT_PARAMS)

    def _save_layout_params_to_disk(self, layout_params: dict[str, Any]) -> dict[str, Any]:
        """Atomically persist normalized 2D layout parameters to ``led_layout.json``."""
        clean = normalize_layout_params(layout_params)
        path = self._led_layout_file()
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(clean, indent=2), encoding="utf-8")
            self._chown_to_user(tmp)
            os.replace(tmp, path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return clean

    @staticmethod
    def _coerce_value_for_schema(value: Any, prop_schema: dict[str, Any]) -> Any:
        """Coerce ``value`` to match a JSON Schema property ``type`` when possible."""
        stype = str(prop_schema.get("type") or "").strip().lower()
        if stype == "boolean":
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if stype == "integer":
            raw_def = prop_schema.get("default")
            fallback_int = 0 if raw_def is None else int(raw_def)
            if isinstance(value, bool):
                return fallback_int
            try:
                return int(round(float(value)))
            except (TypeError, ValueError):
                return fallback_int
        if stype == "number":
            raw_def = prop_schema.get("default")
            fallback_num = 0.0 if raw_def is None else float(raw_def)
            if isinstance(value, bool):
                return fallback_num
            try:
                return float(value)
            except (TypeError, ValueError):
                return fallback_num
        if stype == "string":
            return "" if value is None else str(value)
        return value

    @classmethod
    def _build_schema_compliant_device_config(
        cls,
        raw_device: dict[str, Any],
        led_count: int,
        schema_info: dict[str, Any] | None,
        existing_device: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Merge HyperHDR ``device`` + ``alldevices[type]`` schema defaults under user input.

        HyperHDR's ``config/setconfig`` validates ``config.device`` against both
        the base ``device`` schema and ``alldevices[type]``, where drivers such
        as ``wled``, ``adalight``, ``ddp``, and ``philipshue`` mark internal
        fields (e.g. ``brightnessMaxLevel``, ``enable_ice_rgbw``, ``maxRetry``)
        as ``required: true``. Seeding defaults from ``getschema`` ensures every
        driver passes strict schema validation on save.
        """
        drv_type = str(raw_device.get("type") or "wled").strip() or "wled"
        merged: dict[str, Any] = {
            "type": drv_type,
            "colorOrder": normalize_color_order(raw_device.get("colorOrder"), "rgb"),
            "hardwareLedCount": max(1, int(led_count)),
            "currentLedCount": max(1, int(led_count)),
            "refreshTime": 0,
        }

        # Seed curated driver defaults first so offline staging (when `schema_info` is
        # unavailable) still includes all `required: true` HyperHDR schema properties.
        for item in (*POPULAR_LED_CONTROLLERS, *OPTIONAL_LEGACY_LED_CONTROLLERS):
            if item["type"] == drv_type:
                for k, v in item["defaults"].items():
                    if v is not None:
                        merged[k] = v
                break

        prop_schemas: dict[str, dict[str, Any]] = {}
        if isinstance(schema_info, dict):
            root_props = schema_info.get("properties")
            if isinstance(root_props, dict):
                base_dev = root_props.get("device")
                if isinstance(base_dev, dict) and isinstance(base_dev.get("properties"), dict):
                    for k, ps in base_dev["properties"].items():
                        if isinstance(ps, dict):
                            prop_schemas[k] = ps
                            if ps.get("default") is not None:
                                merged[k] = ps["default"]
                alldevices = root_props.get("alldevices")
                if isinstance(alldevices, dict) and isinstance(alldevices.get(drv_type), dict):
                    drv_props = alldevices[drv_type].get("properties")
                    if isinstance(drv_props, dict):
                        for k, ps in drv_props.items():
                            if isinstance(ps, dict):
                                prop_schemas[k] = ps
                                if ps.get("default") is not None:
                                    merged[k] = ps["default"]

        # Preserve same-driver advanced fields already present in HyperHDR's config.
        if (
            isinstance(existing_device, dict)
            and str(existing_device.get("type") or "").strip() == drv_type
        ):
            for k, v in existing_device.items():
                if v is not None:
                    merged[k] = v

        # Overlay user-edited fields, coercing primitive types to match schema.
        for k, v in raw_device.items():
            if v is None:
                continue
            if k in prop_schemas:
                merged[k] = cls._coerce_value_for_schema(v, prop_schemas[k])
            else:
                merged[k] = v

        merged["type"] = drv_type
        merged["colorOrder"] = normalize_color_order(merged.get("colorOrder"), "rgb")
        merged["hardwareLedCount"] = max(1, int(led_count))
        merged["currentLedCount"] = max(1, int(led_count))
        return merged

    @staticmethod
    def _format_hyperhdr_leds_for_config(raw_leds: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Attach HyperHDR's required ``group: 0`` integer property to each LED zone."""
        sanitized = sanitize_hyperhdr_leds_array(raw_leds)
        return [
            {
                "hmin": item["hmin"],
                "hmax": item["hmax"],
                "vmin": item["vmin"],
                "vmax": item["vmax"],
                "group": 0,
            }
            for item in sanitized
        ]

    @staticmethod
    def _is_leddevice_enabled_in_serverinfo(srv_resp: Any) -> bool:
        srv_info = srv_resp.get("info") if isinstance(srv_resp, dict) else None
        comps = srv_info.get("components") if isinstance(srv_info, dict) else None
        if isinstance(comps, list):
            for comp in comps:
                if (
                    isinstance(comp, dict)
                    and str(comp.get("name") or "").upper() == "LEDDEVICE"
                ):
                    return bool(comp.get("enabled", False))
        return False

    @staticmethod
    def _device_has_configured_target(device_cfg: dict[str, Any] | None) -> bool:
        """Return True if ``device_cfg`` specifies a non-empty host or serial/output target."""
        if not isinstance(device_cfg, dict):
            return False
        drv_type = str(device_cfg.get("type") or "").strip().lower()
        if not drv_type or drv_type == "file":
            return False
        if drv_type == "philipshue":
            return bool(
                str(device_cfg.get("output") or "").strip()
                and str(device_cfg.get("username") or "").strip()
            )
        if (
            drv_type
            in (
                "wled",
                "ddp",
                "hyperk",
                "udpraw",
                "tpm2net",
                "udpe131",
                "udpartnet",
                "nanoleaf",
                "cololight",
            )
            or "host" in device_cfg
        ):
            host = str(device_cfg.get("host") or "").strip()
            if host:
                return True
        output = str(device_cfg.get("output") or "").strip()
        return bool(output)

    @staticmethod
    def _matches_active_hyperhdr_device(
        clean_type: str,
        clean_params: dict[str, Any],
        active_dev: dict[str, Any] | None,
    ) -> bool:
        """Return True if ``(clean_type, clean_params)`` targets HyperHDR's currently saved ``device``."""
        if not isinstance(active_dev, dict):
            return False
        if str(active_dev.get("type") or "").strip().lower() != clean_type:
            return False

        if clean_type == "philipshue":
            req_out = str(clean_params.get("output") or "").strip().lower()
            act_out = str(active_dev.get("output") or "").strip().lower()
            req_user = str(clean_params.get("username") or "").strip()
            act_user = str(active_dev.get("username") or "").strip()
            return bool(req_out and req_user and req_out == act_out and req_user == act_user)

        if clean_type in (
            "wled",
            "ddp",
            "hyperk",
            "udpraw",
            "tpm2net",
            "udpe131",
            "udpartnet",
            "nanoleaf",
            "cololight",
        ) or (
            "host" in clean_params and str(clean_params.get("host") or "").strip()
        ):
            req_host = str(clean_params.get("host") or "").strip().lower()
            act_host = str(active_dev.get("host") or "").strip().lower()
            if not req_host or req_host != act_host:
                return False
            if (
                clean_type in ("ddp", "hyperk", "udpraw", "tpm2net", "udpe131", "udpartnet")
                and clean_params.get("port") is not None
            ):
                try:
                    if int(clean_params["port"]) != int(active_dev.get("port") or 0):
                        return False
                except (TypeError, ValueError):
                    return False
            return True

        req_out = str(clean_params.get("output") or "").strip()
        act_out = str(active_dev.get("output") or "").strip()
        return bool(req_out and req_out == act_out)

    async def get_led_hardware_state(self) -> dict[str, Any]:
        """Frontend/Web RPC: return active controller config, LED layout, and driver catalog."""
        running = await self._can_use_hyperhdr_rpc()

        def _fetch() -> dict[str, Any]:
            device_cfg: dict[str, Any] = {
                "type": "wled",
                "host": "",
                "port": 19446,
                "colorOrder": "rgb",
            }
            leds: list[dict[str, Any]] = []
            schema_info: dict[str, Any] | None = None
            available_types: set[str] | None = None
            led_device_enabled = True
            daemon_ok = False

            if running:
                sock = self._open_rpc_socket(timeout=2.0)
                if sock is not None:
                    try:
                        cfg_resp = self._rpc_call(
                            sock,
                            {"command": "config", "subcommand": "getconfig", "tan": 30},
                            expected_command="config-getconfig",
                            expected_tan=30,
                        )
                        if cfg_resp.get("success", False) and isinstance(cfg_resp.get("info"), dict):
                            daemon_ok = True
                            info = cfg_resp["info"]
                            if isinstance(info.get("device"), dict):
                                device_cfg = dict(info["device"])
                            if isinstance(info.get("leds"), list):
                                leds = sanitize_hyperhdr_leds_array(info["leds"])

                        sch_resp = self._rpc_call(
                            sock,
                            {"command": "config", "subcommand": "getschema", "tan": 31},
                            expected_command="config-getschema",
                            expected_tan=31,
                        )
                        if sch_resp.get("success", False) and isinstance(sch_resp.get("info"), dict):
                            schema_info = sch_resp["info"]

                        srv_resp = self._rpc_call(
                            sock,
                            {"command": "serverinfo", "tan": 32},
                            expected_command="serverinfo",
                            expected_tan=32,
                        )
                        led_device_enabled = self._is_leddevice_enabled_in_serverinfo(srv_resp)
                        srv_info = srv_resp.get("info") if isinstance(srv_resp, dict) else None
                        led_devs = srv_info.get("ledDevices") if isinstance(srv_info, dict) else None
                        avail_list = led_devs.get("available") if isinstance(led_devs, dict) else None
                        if isinstance(avail_list, list) and avail_list:
                            available_types = {
                                str(entry.get("name") or "").strip().lower()
                                for entry in avail_list
                                if isinstance(entry, dict) and str(entry.get("name") or "").strip()
                            }
                    except Exception as e:
                        self.host.logger.debug(f"[HyperLED] get_led_hardware_state RPC read error: {e}")
                    finally:
                        sock.close()

            if not daemon_ok and self.hyperhdr_db_file.is_file():
                try:
                    with self._db_lock:
                        conn = self._open_hyperhdr_db_locked()
                        try:
                            db_dev = self._read_db_setting_locked(conn, "device", instance=0)
                            db_leds = self._read_db_setting_locked(conn, "leds", instance=0)
                        finally:
                            conn.close()
                    if isinstance(db_dev, dict):
                        device_cfg = dict(db_dev)
                    if isinstance(db_leds, list):
                        leds = sanitize_hyperhdr_leds_array(db_leds)
                except Exception as e:
                    self.host.logger.debug(f"[HyperLED] get_led_hardware_state DB fallback error: {e}")

            layout_params = self._load_saved_layout_params(existing_led_count=len(leds))
            if not leds:
                leds = generate_led_layout(layout_params)["leds"]
            drivers = extract_driver_schemas(schema_info, available_types=available_types)
            saved_type = str(device_cfg.get("type") or "").strip()
            if saved_type and not any(d.get("type") == saved_type for d in drivers):
                drivers.append(
                    {
                        "type": saved_type,
                        "label": resolve_driver_label(saved_type),
                        "category": "other",
                        "supports_discover": True,
                        "supports_identify": saved_type != "file",
                        "defaults": {"type": saved_type, "colorOrder": "rgb"},
                        "fields": [],
                    }
                )

            return {
                "running": bool(daemon_ok),
                "led_device_enabled": bool(led_device_enabled),
                "device": device_cfg,
                "leds": leds,
                "layout_params": layout_params,
                "drivers": drivers,
            }

        return await asyncio.to_thread(_fetch)

    async def discover_led_devices(self, driver_type: str) -> list[dict[str, str]]:
        """Frontend/Web RPC: auto-discover LAN/USB LED controllers via ``leddevice/discover``."""
        clean_type = str(driver_type or "").strip().lower()
        if not clean_type:
            return []
        if not await self._can_use_hyperhdr_rpc():
            raise RuntimeError("Start HyperHDR first to scan for LED controllers")

        def _discover() -> list[dict[str, str]]:
            sock = self._open_rpc_socket(timeout=5.0)
            if sock is None:
                raise RuntimeError("Could not connect to HyperHDR JSON-RPC")
            try:
                resp = self._rpc_call(
                    sock,
                    {
                        "command": "leddevice",
                        "subcommand": "discover",
                        "ledDeviceType": clean_type,
                        "params": {},
                        "tan": 33,
                    },
                    expected_command="leddevice-discover",
                    expected_tan=33,
                )
                info = resp.get("info") if isinstance(resp, dict) else None
                return normalize_discovered_devices(clean_type, info if isinstance(info, dict) else None)
            finally:
                sock.close()

        return await asyncio.to_thread(_discover)

    async def identify_led_device(
        self,
        driver_type: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Frontend/Web RPC: blink/identify a physical LED controller reliably.

        Because HyperHDR's ``DriverNetWled`` and serial/UDP drivers inherit an
        empty ``LedDevice::identify()`` no-op in C++, this method routes blink
        requests intelligently:
        1. If ``(driver_type, params)`` matches HyperHDR's active saved controller
           and ``LEDDEVICE`` is online, pulses 3 crisp priority-2 flashes directly
           through HyperHDR (works for WLED, Adalight, Skydimo, DDP, TPM2, Hue, etc.).
        2. For unsaved or offline-daemon WLED / DDP / UDP-Raw targets, probes and
           blinks the controller directly over LAN (restoring WLED's state).
        3. For drivers with native HyperHDR ``LedDevice::identify`` overrides
           (Cololight, Nanoleaf, Hue, Yeelight, Lifx, Wiz, AtmoOrb), invokes
           ``leddevice/identify``.
        """
        await self._cancel_led_test_task()
        clean_type = str(driver_type or "").strip().lower()
        if not clean_type:
            raise ValueError("Missing LED controller driver type")
        if clean_type == "file":
            return {"ok": False, "message": "Debug / File output has no physical LEDs to blink"}

        clean_params = dict(params) if isinstance(params, dict) else {}
        can_rpc = await self._can_use_hyperhdr_rpc()

        active_dev: dict[str, Any] | None = None
        active_leds_len = 0
        led_device_enabled = False

        if can_rpc:
            def _inspect_active() -> tuple[dict[str, Any] | None, int, bool]:
                sock = self._open_rpc_socket(timeout=2.0)
                if sock is None:
                    return None, 0, False
                try:
                    cfg_resp = self._rpc_call(
                        sock,
                        {"command": "config", "subcommand": "getconfig", "tan": 130},
                        expected_command="config-getconfig",
                        expected_tan=130,
                    )
                    info = cfg_resp.get("info") if isinstance(cfg_resp, dict) else None
                    dev = dict(info["device"]) if isinstance(info, dict) and isinstance(info.get("device"), dict) else None
                    leds_len = len(info["leds"]) if isinstance(info, dict) and isinstance(info.get("leds"), list) else 0
                    srv_resp = self._rpc_call(
                        sock,
                        {"command": "serverinfo", "tan": 131},
                        expected_command="serverinfo",
                        expected_tan=131,
                    )
                    enabled = self._is_leddevice_enabled_in_serverinfo(srv_resp)
                    return dev, leds_len, enabled
                finally:
                    sock.close()

            active_dev, active_leds_len, led_device_enabled = await asyncio.to_thread(_inspect_active)

        try:
            led_count_hint = max(
                1,
                int(
                    clean_params.get("currentLedCount")
                    or clean_params.get("hardwareLedCount")
                    or active_leds_len
                    or 60
                ),
            )
        except (TypeError, ValueError):
            led_count_hint = active_leds_len or 60

        matches_active = self._matches_active_hyperhdr_device(clean_type, clean_params, active_dev)

        # 1. Active saved controller on running HyperHDR -> blink via priority channel
        if can_rpc and matches_active:
            def _blink_active_hyperhdr() -> tuple[bool, str]:
                sock = self._open_rpc_socket(timeout=5.0)
                if sock is None:
                    return False, "Could not connect to HyperHDR JSON-RPC"
                try:
                    is_ready = led_device_enabled
                    if not is_ready:
                        self._rpc_call(
                            sock,
                            {
                                "command": "componentstate",
                                "componentstate": {"component": "LEDDEVICE", "state": True},
                                "tan": 132,
                            },
                            expected_command="componentstate",
                            expected_tan=132,
                        )
                        time.sleep(0.3)
                        srv_resp = self._rpc_call(
                            sock,
                            {"command": "serverinfo", "tan": 133},
                            expected_command="serverinfo",
                            expected_tan=133,
                        )
                        is_ready = self._is_leddevice_enabled_in_serverinfo(srv_resp)

                    if not is_ready:
                        return False, ""

                    # Clear any active priority-0 boot foreground effect so flashes are visible.
                    self._rpc_call(
                        sock,
                        {"command": "clear", "priority": -1, "tan": 134},
                        expected_command="clear",
                        expected_tan=134,
                    )
                    for step_idx in range(3):
                        on_payload = build_rgb_wizard_color_payload(
                            "cyan", duration_ms=2000, tan=140 + step_idx * 2
                        )
                        self._rpc_call(sock, on_payload, expected_tan=140 + step_idx * 2)
                        time.sleep(0.32)
                        off_payload = build_rgb_wizard_color_payload(
                            "black", duration_ms=2000, tan=141 + step_idx * 2
                        )
                        self._rpc_call(sock, off_payload, expected_tan=141 + step_idx * 2)
                        time.sleep(0.36)

                    self._rpc_call(
                        sock,
                        {"command": "clear", "priority": WIZARD_PRIORITY, "tan": 149},
                        expected_command="clear",
                        expected_tan=149,
                    )
                    return True, f"Blinked active {clean_type.upper()} LED strip (3 flashes)"
                finally:
                    sock.close()

            ok_active, msg_active = await asyncio.to_thread(_blink_active_hyperhdr)
            if ok_active:
                return {"ok": True, "message": msg_active}
            # If active WLED device was in error, fall through to direct WLED probe
            # so the user gets the exact network error (or immediate recovery).
            if clean_type != "wled":
                return {
                    "ok": False,
                    "message": (
                        f"{clean_type.upper()} controller is offline or could not be opened — "
                        "verify cable/address and click Save LED Hardware & Layout"
                    ),
                }

        # 2. Direct LAN blink for WLED (works even before saving or while HyperHDR is stopped)
        if clean_type == "wled":
            raw_host = str(clean_params.get("host") or "").strip()
            ok, msg = await asyncio.to_thread(blink_wled_direct, raw_host, led_count_hint)
            return {"ok": ok, "message": msg}

        # 3. Direct LAN blink for DDP / Hyperk / UDP-Raw (works even before saving)
        if clean_type in ("ddp", "hyperk", "udpraw"):
            raw_host = str(clean_params.get("host") or "").strip()
            try:
                port = int(clean_params.get("port") or 0)
            except (TypeError, ValueError):
                port = 0
            ok, msg = await asyncio.to_thread(
                blink_ddp_or_udpraw_direct,
                clean_type,
                raw_host,
                port,
                led_count_hint,
            )
            return {"ok": ok, "message": msg}

        if not can_rpc:
            return {"ok": False, "message": "Start HyperHDR first to blink/identify LEDs"}

        # 4. Drivers with native C++ LedDevice::identify(params) implementations
        if clean_type in NATIVE_HYPERHDR_IDENTIFY_DRIVERS:
            target_addr = str(clean_params.get("host") or clean_params.get("output") or "").strip()
            if not target_addr:
                return {
                    "ok": False,
                    "message": f"Enter or scan a {clean_type.upper()} address first to blink LEDs",
                }

            def _native_identify() -> dict[str, Any]:
                sock = self._open_rpc_socket(timeout=5.0)
                if sock is None:
                    raise RuntimeError("Could not connect to HyperHDR JSON-RPC")
                try:
                    resp = self._rpc_call(
                        sock,
                        {
                            "command": "leddevice",
                            "subcommand": "identify",
                            "ledDeviceType": clean_type,
                            "params": clean_params,
                            "tan": 34,
                        },
                        expected_command="leddevice-identify",
                        expected_tan=34,
                    )
                    ok = bool(resp.get("success", False))
                    return {
                        "ok": ok,
                        "message": (
                            f"Sent blink/identify signal to {clean_type.upper()} controller"
                            if ok
                            else f"Identify failed: {resp.get('error') or 'controller did not respond'}"
                        ),
                    }
                finally:
                    sock.close()

            return await asyncio.to_thread(_native_identify)

        # 5. Serial / USB drivers not yet saved to HyperHDR
        return {
            "ok": False,
            "message": (
                f"Click 'Save LED Hardware & Layout' first to connect {clean_type.upper()}, "
                "then click Blink / Identify LEDs to test."
            ),
        }

    async def save_led_hardware_config(
        self,
        device_cfg: dict[str, Any],
        layout_params: dict[str, Any],
    ) -> dict[str, Any]:
        """Frontend/Web RPC: validate, persist, and hot-apply ``device`` + ``leds`` layout."""
        await self._cancel_led_test_task()
        if not isinstance(device_cfg, dict):
            raise ValueError("device_cfg must be an object")
        if not isinstance(layout_params, dict):
            raise ValueError("layout_params must be an object")

        generated = generate_led_layout(layout_params)
        norm_layout = generated["params"]
        hyperhdr_leds = self._format_hyperhdr_leds_for_config(generated["leds"])
        if not hyperhdr_leds:
            raise ValueError("Configure at least 1 LED across Top, Bottom, Left, or Right edges")

        await asyncio.to_thread(self._save_layout_params_to_disk, norm_layout)
        can_rpc = await self._can_use_hyperhdr_rpc()
        is_local = self._is_local_host(self.config.get("host", "127.0.0.1"))
        drv_type = str(device_cfg.get("type") or "wled").strip() or "wled"

        def _apply_live() -> tuple[bool, str]:
            sock = self._open_rpc_socket(timeout=4.0)
            if sock is None:
                return False, "Could not connect to HyperHDR JSON-RPC"
            try:
                cfg_resp = self._rpc_call(
                    sock,
                    {"command": "config", "subcommand": "getconfig", "tan": 35},
                    expected_command="config-getconfig",
                    expected_tan=35,
                )
                if not (cfg_resp.get("success", False) and isinstance(cfg_resp.get("info"), dict)):
                    return False, f"getconfig failed: {cfg_resp.get('error') or cfg_resp}"

                sch_resp = self._rpc_call(
                    sock,
                    {"command": "config", "subcommand": "getschema", "tan": 36},
                    expected_command="config-getschema",
                    expected_tan=36,
                )
                schema_info = (
                    sch_resp["info"]
                    if sch_resp.get("success", False) and isinstance(sch_resp.get("info"), dict)
                    else None
                )

                full_cfg = dict(cfg_resp["info"])
                existing_dev = full_cfg.get("device") if isinstance(full_cfg.get("device"), dict) else None
                clean_dev = self._build_schema_compliant_device_config(
                    device_cfg,
                    len(hyperhdr_leds),
                    schema_info,
                    existing_device=existing_dev,
                )
                full_cfg["device"] = clean_dev
                full_cfg["leds"] = hyperhdr_leds

                set_resp = self._rpc_call(
                    sock,
                    {
                        "command": "config",
                        "subcommand": "setconfig",
                        "config": full_cfg,
                        "tan": 37,
                    },
                    expected_command="config-setconfig",
                    expected_tan=37,
                )
                if not set_resp.get("success", False):
                    return False, f"HyperHDR rejected hardware config: {set_resp.get('error') or set_resp}"

                # Cycle LEDDEVICE off -> on so the newly saved controller driver
                # re-opens its UDP socket or serial port immediately.
                self._rpc_call(
                    sock,
                    {
                        "command": "componentstate",
                        "componentstate": {"component": "LEDDEVICE", "state": False},
                        "tan": 38,
                    },
                    expected_command="componentstate",
                    expected_tan=38,
                )
                self._rpc_call(
                    sock,
                    {
                        "command": "componentstate",
                        "componentstate": {"component": "LEDDEVICE", "state": True},
                        "tan": 39,
                    },
                    expected_command="componentstate",
                    expected_tan=39,
                )
                return True, f"Applied {drv_type.upper()} controller and {len(hyperhdr_leds)}-LED layout live"
            finally:
                sock.close()

        if can_rpc:
            ok, msg = await asyncio.to_thread(_apply_live)
            await self._emit_status_update(force=True)
            return {"ok": ok, "running": True, "total_leds": len(hyperhdr_leds), "message": msg}

        if is_local:
            def _stage_offline() -> None:
                clean_dev = self._build_schema_compliant_device_config(
                    device_cfg,
                    len(hyperhdr_leds),
                    None,
                )
                with self._db_lock:
                    conn = self._open_hyperhdr_db_locked()
                    try:
                        existing_dev = self._read_db_setting_locked(conn, "device", instance=0)
                        if (
                            isinstance(existing_dev, dict)
                            and str(existing_dev.get("type") or "").strip() == drv_type
                        ):
                            clean_dev = {**existing_dev, **clean_dev}
                        self._write_db_setting_locked(conn, "device", clean_dev, instance=0)
                        self._write_db_setting_locked(conn, "leds", hyperhdr_leds, instance=0)
                        conn.commit()
                    finally:
                        conn.close()

            await asyncio.to_thread(_stage_offline)
            return {
                "ok": True,
                "running": False,
                "total_leds": len(hyperhdr_leds),
                "message": f"Saved {drv_type.upper()} controller and {len(hyperhdr_leds)}-LED layout (will activate when HyperHDR starts)",
            }

        return {
            "ok": False,
            "running": False,
            "total_leds": len(hyperhdr_leds),
            "message": "HyperHDR is offline",
        }

    async def run_rgb_wizard_stage(self, stage: str) -> dict[str, Any]:
        """Frontend/Web RPC: display solid Red or Green test color for the 2-click RGB wizard."""
        await self._cancel_led_test_task()
        payload = build_rgb_wizard_color_payload(stage, duration_ms=20000, tan=40)
        if not await self._can_use_hyperhdr_rpc():
            raise RuntimeError("HyperHDR is not running")

        def _send() -> bool:
            sock = self._open_rpc_socket(timeout=2.0)
            if sock is None:
                raise RuntimeError("Could not connect to HyperHDR JSON-RPC")
            try:
                # Cancel any active blinkIndex override or boot effect so the test color shows cleanly.
                self._rpc_call(
                    sock,
                    build_led_blink_index_payload(-2, tan=150),
                    expected_command="leddevice-identify",
                    expected_tan=150,
                )
                self._rpc_call(
                    sock,
                    {"command": "clear", "priority": -1, "tan": 151},
                    expected_command="clear",
                    expected_tan=151,
                )
                resp = self._rpc_call(sock, payload, expected_tan=40)
                return bool(resp.get("success", False))
            finally:
                sock.close()

        ok = await asyncio.to_thread(_send)
        if not ok:
            raise RuntimeError("HyperHDR rejected RGB wizard test color")
        return {"ok": True, "stage": stage}

    async def complete_rgb_wizard(
        self,
        red_seen: str,
        green_seen: str,
        current_order: str = "rgb",
    ) -> dict[str, str]:
        """Frontend/Web RPC: clear RGB wizard test color and compute true physical ``colorOrder``."""
        resolved = resolve_rgb_byte_order(red_seen, green_seen, current_order)
        await self.stop_led_wizard_test()
        return {"color_order": resolved}

    def _prepare_hyperhdr_for_led_index_test_sync(
        self,
        target_count: int,
        layout_params: dict[str, Any] | None = None,
        initial_blink_index: int = 0,
    ) -> int:
        """Ensure ``LEDDEVICE`` is ready, sync ``leds`` length, prime black buffer, and light ``initial_blink_index``."""
        sock = self._open_rpc_socket(timeout=4.0)
        if sock is None:
            raise RuntimeError("Could not connect to HyperHDR JSON-RPC")
        try:
            cfg_resp = self._rpc_call(
                sock,
                {"command": "config", "subcommand": "getconfig", "tan": 160},
                expected_command="config-getconfig",
                expected_tan=160,
            )
            if not (cfg_resp.get("success", False) and isinstance(cfg_resp.get("info"), dict)):
                raise RuntimeError("Failed reading HyperHDR hardware configuration")

            full_cfg = dict(cfg_resp["info"])
            dev_cfg = dict(full_cfg["device"]) if isinstance(full_cfg.get("device"), dict) else {}
            if not self._device_has_configured_target(dev_cfg):
                raise RuntimeError(
                    "Configure and click 'Save LED Hardware & Layout' in Section 1 first so HyperHDR knows your controller address"
                )

            current_leds = full_cfg.get("leds") if isinstance(full_cfg.get("leds"), list) else []
            desired_count = max(1, min(1024, int(target_count or len(current_leds) or 1)))

            if len(current_leds) != desired_count:
                if isinstance(layout_params, dict):
                    gen_leds = generate_led_layout(layout_params)["leds"]
                else:
                    gen_leds = []
                if len(gen_leds) != desired_count:
                    step = 1.0 / desired_count
                    gen_leds = [
                        {
                            "hmin": round(i * step, 4),
                            "hmax": round((i + 1) * step, 4),
                            "vmin": 0.0,
                            "vmax": 0.08,
                        }
                        for i in range(desired_count)
                    ]
                full_cfg["leds"] = self._format_hyperhdr_leds_for_config(gen_leds)
                dev_cfg["currentLedCount"] = desired_count
                dev_cfg["hardwareLedCount"] = max(
                    desired_count, int(dev_cfg.get("hardwareLedCount") or desired_count)
                )
                full_cfg["device"] = dev_cfg
                self._rpc_call(
                    sock,
                    {
                        "command": "config",
                        "subcommand": "setconfig",
                        "config": full_cfg,
                        "tan": 161,
                    },
                    expected_command="config-setconfig",
                    expected_tan=161,
                )
                # Let HyperHDR finish hot-reloading LedDevice on its worker thread
                # before arming `_blinkIndex` on the new LedDevice instance.
                time.sleep(0.25)

            srv_resp = self._rpc_call(
                sock,
                {"command": "serverinfo", "tan": 162},
                expected_command="serverinfo",
                expected_tan=162,
            )
            if not self._is_leddevice_enabled_in_serverinfo(srv_resp):
                self._rpc_call(
                    sock,
                    {
                        "command": "componentstate",
                        "componentstate": {"component": "LEDDEVICE", "state": True},
                        "tan": 163,
                    },
                    expected_command="componentstate",
                    expected_tan=163,
                )
                time.sleep(0.25)
                srv_resp = self._rpc_call(
                    sock,
                    {"command": "serverinfo", "tan": 164},
                    expected_command="serverinfo",
                    expected_tan=164,
                )
                if not self._is_leddevice_enabled_in_serverinfo(srv_resp):
                    raise RuntimeError(
                        f"{str(dev_cfg.get('type') or 'LED').upper()} controller is offline or disconnected — check address/cable and save"
                    )

            clamped_idx = max(0, min(desired_count - 1, int(initial_blink_index)))
            # Arm `_blinkIndex` BEFORE priming black so every smoothing frame
            # emitted during startup already masks all other LEDs to (0, 0, 0).
            self._rpc_call(
                sock,
                build_led_blink_index_payload(clamped_idx, tan=165),
                expected_command="leddevice-identify",
                expected_tan=165,
            )
            self._rpc_call(
                sock,
                {"command": "clear", "priority": -1, "tan": 166},
                expected_command="clear",
                expected_tan=166,
            )
            self._rpc_call(
                sock,
                build_rgb_wizard_color_payload("black", duration_ms=15000, tan=167),
                expected_tan=167,
            )
            time.sleep(0.10)
            # Re-trigger `identifyLed` so drivers like WLED that resize `_ledCount`
            # on the first frame immediately transmit the packet with fresh `_blinkTime`.
            self._rpc_call(
                sock,
                build_led_blink_index_payload(clamped_idx, tan=168),
                expected_command="leddevice-identify",
                expected_tan=168,
            )
            return desired_count
        finally:
            sock.close()

    def _send_blink_index_sync(self, led_index: int, tan: int = 170) -> None:
        sock = self._open_rpc_socket(timeout=1.5)
        if sock is None:
            return
        try:
            self._rpc_call(
                sock,
                build_led_blink_index_payload(led_index, tan=tan),
                expected_command="leddevice-identify",
                expected_tan=tan,
            )
        finally:
            sock.close()

    def _nudge_smoothing_for_blink_phase_sync(self, rgb: list[int], tan: int = 175) -> None:
        """Push a priority-2 color update so ``LedDevice::rewriteLEDs`` refreshes ``_blinkIndex`` color phase."""
        sock = self._open_rpc_socket(timeout=1.5)
        if sock is None:
            return
        try:
            self._rpc_call(
                sock,
                {
                    "command": "color",
                    "priority": WIZARD_PRIORITY,
                    "color": rgb,
                    "duration": 5000,
                    "origin": "HyperLED-BlinkPhase",
                    "tan": tan,
                },
                expected_tan=tan,
            )
        finally:
            sock.close()

    def _clear_hyperhdr_blink_and_wizard_sync(self) -> bool:
        """Reset ``_blinkIndex = -1``, flush a clean black frame, and release ``WIZARD_PRIORITY``."""
        sock = self._open_rpc_socket(timeout=1.5)
        if sock is None:
            return False
        try:
            # 1. Passing -2 (< 0 and != -1) enters LedDevice::identifyLed and sets _blinkIndex = -1.
            self._rpc_call(
                sock,
                build_led_blink_index_payload(-2, tan=180),
                expected_command="leddevice-identify",
                expected_tan=180,
            )
            # 2. Force InfiniteSmoothing to emit a fresh black frame so idle strips
            #    (when capture & background effects are off) don't keep the last LED lit.
            self._rpc_call(
                sock,
                {
                    "command": "color",
                    "priority": WIZARD_PRIORITY,
                    "color": [1, 1, 1],
                    "duration": 150,
                    "origin": "HyperLED-Clear",
                    "tan": 181,
                },
                expected_tan=181,
            )
            time.sleep(0.035)
            self._rpc_call(
                sock,
                {
                    "command": "color",
                    "priority": WIZARD_PRIORITY,
                    "color": [0, 0, 0],
                    "duration": 150,
                    "origin": "HyperLED-Clear",
                    "tan": 182,
                },
                expected_tan=182,
            )
            time.sleep(0.05)
            resp = self._rpc_call(
                sock,
                {"command": "clear", "priority": WIZARD_PRIORITY, "tan": 42},
                expected_command="clear",
                expected_tan=42,
            )
            return bool(resp.get("success", False))
        finally:
            sock.close()

    async def _run_direction_chase_loop(self, schedule: list[tuple[int, float]]) -> None:
        """Background coroutine stepping ``blinkIndex`` along ``#1 -> #2 -> ...``."""
        try:
            for step_no, (led_idx, dwell_s) in enumerate(schedule):
                if step_no > 0:
                    await asyncio.to_thread(
                        self._send_blink_index_sync, led_idx, 200 + (step_no % 50)
                    )
                await asyncio.sleep(dwell_s)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] LED direction chase interrupted: {e}")
        finally:
            if not getattr(self, "_shutting_down", False) and await self._can_use_hyperhdr_rpc():
                await asyncio.to_thread(self._clear_hyperhdr_blink_and_wizard_sync)

    async def _run_single_led_blink_loop(self) -> None:
        """Background coroutine cycling a single ``blinkIndex`` LED through Red -> Green -> Blue -> Clear."""
        try:
            await asyncio.sleep(1.55)
            await asyncio.to_thread(self._nudge_smoothing_for_blink_phase_sync, [1, 1, 1], 190)
            await asyncio.sleep(1.50)
            await asyncio.to_thread(self._nudge_smoothing_for_blink_phase_sync, [0, 0, 0], 191)
            await asyncio.sleep(1.45)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] Single-LED blink interrupted: {e}")
        finally:
            if not getattr(self, "_shutting_down", False) and await self._can_use_hyperhdr_rpc():
                await asyncio.to_thread(self._clear_hyperhdr_blink_and_wizard_sync)

    async def test_led_layout_direction(
        self,
        total_leds: int,
        layout_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Frontend/Web RPC: highlight physical LED #1 and chase along the wiring direction."""
        await self._cancel_led_test_task()
        if not await self._can_use_hyperhdr_rpc():
            raise RuntimeError("Start HyperHDR first to test physical LED #1 & direction")

        actual_count = await asyncio.to_thread(
            self._prepare_hyperhdr_for_led_index_test_sync,
            int(total_leds or 1),
            layout_params if isinstance(layout_params, dict) else None,
            0,
        )
        schedule = build_led_direction_chase_sequence(actual_count, start_index=0, cycles=3)
        duration_ms = int(round(sum(dwell for _, dwell in schedule) * 1000))
        self._led_test_task = asyncio.create_task(self._run_direction_chase_loop(schedule))
        return {"ok": True, "total_leds": actual_count, "duration_ms": duration_ms}

    async def blink_physical_led(
        self,
        led_index: int,
        total_leds: int = 0,
        layout_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Frontend/Web RPC: blink a single physical LED index (Red -> Green -> Blue) when clicked in the 2D layout."""
        await self._cancel_led_test_task()
        if not await self._can_use_hyperhdr_rpc():
            raise RuntimeError("Start HyperHDR first to blink an individual physical LED")

        idx = max(0, int(led_index))
        actual_count = await asyncio.to_thread(
            self._prepare_hyperhdr_for_led_index_test_sync,
            max(idx + 1, int(total_leds or 0)),
            layout_params if isinstance(layout_params, dict) else None,
            idx,
        )
        clamped = min(idx, actual_count - 1)
        self._led_test_task = asyncio.create_task(self._run_single_led_blink_loop())
        return {"ok": True, "led_index": clamped, "duration_ms": 4500}

    async def stop_led_wizard_test(self) -> dict[str, Any]:
        """Frontend/Web RPC: stop any running direction/blink test and clear wizard priority."""
        await self._cancel_led_test_task()
        if not await self._can_use_hyperhdr_rpc():
            return {"ok": True}

        ok = await asyncio.to_thread(self._clear_hyperhdr_blink_and_wizard_sync)
        return {"ok": ok}

    async def sample_live_led_colors(self) -> dict[str, Any]:
        """Frontend/Web RPC: sample one live ``ledcolors`` RGB frame for the 2D SVG preview."""
        if not await self._can_use_hyperhdr_rpc():
            return {"colors": []}

        def _sample() -> list[list[int]]:
            sock = self._open_rpc_socket(timeout=0.6)
            if sock is None:
                return []
            try:
                sock.sendall(
                    (
                        json.dumps(
                            {
                                "command": "ledcolors",
                                "subcommand": "ledstream-start",
                                "tan": 43,
                            }
                        )
                        + "\n"
                    ).encode("utf-8")
                )
                buf = bytearray()
                colors: list[list[int]] = []
                for _ in range(10):
                    while b"\n" in buf:
                        raw_line, rest = buf.split(b"\n", 1)
                        buf = bytearray(rest)
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        try:
                            msg = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(msg, dict):
                            continue
                        if msg.get("command") == "ledcolors-ledstream-update":
                            result = msg.get("result")
                            flat = result.get("leds") if isinstance(result, dict) else None
                            if isinstance(flat, list) and len(flat) >= 3:
                                for idx in range(0, len(flat) - 2, 3):
                                    colors.append(
                                        [
                                            max(0, min(255, int(flat[idx]))),
                                            max(0, min(255, int(flat[idx + 1]))),
                                            max(0, min(255, int(flat[idx + 2]))),
                                        ]
                                    )
                            break
                    if colors:
                        break
                    try:
                        chunk = sock.recv(16384)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                try:
                    sock.sendall(
                        (
                            json.dumps(
                                {
                                    "command": "ledcolors",
                                    "subcommand": "ledstream-stop",
                                    "tan": 44,
                                }
                            )
                            + "\n"
                        ).encode("utf-8")
                    )
                except OSError:
                    pass
                return colors
            finally:
                sock.close()

        colors = await asyncio.to_thread(_sample)
        return {"colors": colors}

    async def enable_live_leds_output(self) -> dict[str, Any]:
        """Frontend/Web RPC: clear any single-LED blink/wizard mask and ensure ``LEDDEVICE`` is live."""
        await self._cancel_led_test_task()
        if not await self._can_use_hyperhdr_rpc():
            return {"ok": False, "running": False}

        def _activate_live() -> bool:
            sock = self._open_rpc_socket(timeout=2.0)
            if sock is None:
                return False
            try:
                # Reset any active `_blinkIndex` mask and release `WIZARD_PRIORITY`
                # without pulsing black so live capture / effect output shows immediately.
                self._rpc_call(
                    sock,
                    build_led_blink_index_payload(-2, tan=185),
                    expected_command="leddevice-identify",
                    expected_tan=185,
                )
                self._rpc_call(
                    sock,
                    {"command": "clear", "priority": WIZARD_PRIORITY, "tan": 186},
                    expected_command="clear",
                    expected_tan=186,
                )
                srv_resp = self._rpc_call(
                    sock,
                    {"command": "serverinfo", "tan": 187},
                    expected_command="serverinfo",
                    expected_tan=187,
                )
                if not self._is_leddevice_enabled_in_serverinfo(srv_resp):
                    self._rpc_call(
                        sock,
                        {
                            "command": "componentstate",
                            "componentstate": {"component": "LEDDEVICE", "state": True},
                            "tan": 188,
                        },
                        expected_command="componentstate",
                        expected_tan=188,
                    )
                return True
            finally:
                sock.close()

        ok = await asyncio.to_thread(_activate_live)
        return {"ok": ok, "running": ok}

    # ---------------------------------------------------
    # On-demand FlatBuffers live video tap (fullscreen LED picker)
    # ---------------------------------------------------

    def _init_video_tap_state(self) -> None:
        self._video_tap_lock: asyncio.Lock | None = None
        self._video_tap_server: asyncio.AbstractServer | None = None
        self._video_tap_sock_path: str = ""
        self._video_tap_active: bool = False
        self._video_tap_last_poll_mono: float = 0.0
        self._video_tap_watchdog_task: asyncio.Task | None = None
        self._video_tap_client_tasks: set[asyncio.Task] = set()
        self._video_tap_frame_event: asyncio.Event | None = None
        self._video_tap_seq: int = 0
        self._video_tap_latest_frame: tuple[int, float, int, int, bytes] | None = None

    def _ensure_video_tap_locks(self) -> None:
        if getattr(self, "_video_tap_lock", None) is None:
            self._video_tap_lock = asyncio.Lock()
        if getattr(self, "_video_tap_frame_event", None) is None:
            self._video_tap_frame_event = asyncio.Event()

    @staticmethod
    def _extract_flatbuf_raw_image(payload: bytes | bytearray | memoryview) -> tuple[int, int, bytes] | None:
        """Extract ``(width, height, rgb24_bytes)`` from a ``hyperionnet.Request`` FlatBuffer if it carries ``RawImage``."""
        n = len(payload)
        if n < 28:
            return None

        def _vtable(table_off: int) -> tuple[int, int] | None:
            if table_off < 4 or table_off + 4 > n:
                return None
            soff = struct.unpack_from("<i", payload, table_off)[0]
            vt_off = table_off - soff
            if vt_off < 0 or vt_off + 4 > n:
                return None
            vt_len = struct.unpack_from("<H", payload, vt_off)[0]
            if vt_len < 4 or vt_off + vt_len > n:
                return None
            return vt_off, vt_len

        def _field(table_off: int, vt_off: int, vt_len: int, slot: int) -> int:
            pos = 4 + slot * 2
            if pos + 2 > vt_len:
                return 0
            rel = struct.unpack_from("<H", payload, vt_off + pos)[0]
            return (table_off + rel) if rel else 0

        root_off = struct.unpack_from("<I", payload, 0)[0]
        req_vt = _vtable(root_off)
        if req_vt is None:
            return None
        f_cmd_type = _field(root_off, req_vt[0], req_vt[1], 0)
        # Command union: Color=1, Image=2, Clear=3, Register=4
        if not f_cmd_type or f_cmd_type + 1 > n or payload[f_cmd_type] != 2:
            return None
        f_cmd = _field(root_off, req_vt[0], req_vt[1], 1)
        if not f_cmd or f_cmd + 4 > n:
            return None
        img_off = f_cmd + struct.unpack_from("<I", payload, f_cmd)[0]

        img_vt = _vtable(img_off)
        if img_vt is None:
            return None
        f_dtype = _field(img_off, img_vt[0], img_vt[1], 0)
        # ImageType union: RawImage=1, NV12Image=2
        if not f_dtype or f_dtype + 1 > n or payload[f_dtype] != 1:
            return None
        f_data = _field(img_off, img_vt[0], img_vt[1], 1)
        if not f_data or f_data + 4 > n:
            return None
        raw_off = f_data + struct.unpack_from("<I", payload, f_data)[0]

        raw_vt = _vtable(raw_off)
        if raw_vt is None:
            return None
        f_vec = _field(raw_off, raw_vt[0], raw_vt[1], 0)
        f_w = _field(raw_off, raw_vt[0], raw_vt[1], 1)
        f_h = _field(raw_off, raw_vt[0], raw_vt[1], 2)
        if not (f_vec and f_w and f_h):
            return None
        if f_vec + 4 > n or f_w + 4 > n or f_h + 4 > n:
            return None

        width = struct.unpack_from("<i", payload, f_w)[0]
        height = struct.unpack_from("<i", payload, f_h)[0]
        if width <= 0 or height <= 0 or width > 4096 or height > 4096:
            return None

        vec_off = f_vec + struct.unpack_from("<I", payload, f_vec)[0]
        if vec_off < 0 or vec_off + 4 > n:
            return None
        vec_len = struct.unpack_from("<I", payload, vec_off)[0]
        expected_len = width * height * 3
        if vec_len < expected_len or vec_off + 4 + expected_len > n:
            return None

        return width, height, bytes(payload[vec_off + 4 : vec_off + 4 + expected_len])

    @staticmethod
    def _encode_rgb24_to_png_data_uri(
        rgb: bytes,
        width: int,
        height: int,
        max_width: int = 320,
        max_height: int = 180,
    ) -> tuple[str, int, int]:
        """Encode an RGB24 frame into a ``data:image/png;base64,...`` URI using stdlib ``zlib``."""
        out_w = width
        out_h = height
        if width > max_width or height > max_height:
            scale = max(width / float(max_width), height / float(max_height))
            out_w = max(1, int(round(width / scale)))
            out_h = max(1, int(round(height / scale)))
            x_byte_offs = [(x * width // out_w) * 3 for x in range(out_w)]
            in_stride = width * 3
            rows: list[bytes] = []
            for y in range(out_h):
                src_row_off = (y * height // out_h) * in_stride
                line = bytearray(1 + out_w * 3)
                dst = 1
                for xb in x_byte_offs:
                    s = src_row_off + xb
                    line[dst : dst + 3] = rgb[s : s + 3]
                    dst += 3
                rows.append(bytes(line))
            raw_scanlines = b"".join(rows)
        else:
            stride = width * 3
            raw_scanlines = b"".join(
                b"\x00" + rgb[row_off : row_off + stride]
                for row_off in range(0, height * stride, stride)
            )

        def _chunk(tag: bytes, data: bytes) -> bytes:
            crc = zlib.crc32(tag + data) & 0xFFFFFFFF
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

        ihdr = struct.pack(">IIBBBBB", out_w, out_h, 8, 2, 0, 0, 0)
        compressed = zlib.compress(raw_scanlines, level=1)
        png = (
            b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", compressed)
            + _chunk(b"IEND", b"")
        )
        return f"data:image/png;base64,{base64.b64encode(png).decode('ascii')}", out_w, out_h

    async def _open_video_tap_upstream(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self.config.get("connection_type") == "socket":
            real_sock = self._get_active_flatbuf_socket_path()
            return await asyncio.wait_for(
                asyncio.open_unix_connection(real_sock),
                timeout=2.0,
            )
        host = self._strip_host_brackets(str(self.config.get("host") or "127.0.0.1").strip()) or "127.0.0.1"
        port = int(self.config.get("port", 19400))
        return await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=2.0,
        )

    async def _handle_video_tap_client(
        self,
        bridge_reader: asyncio.StreamReader,
        bridge_writer: asyncio.StreamWriter,
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._video_tap_client_tasks.add(task)
        up_writer: asyncio.StreamWriter | None = None
        try:
            up_reader, up_writer = await self._open_video_tap_upstream()

            async def _pump_bridge_to_upstream() -> None:
                frame_buf = bytearray()
                parse_ok = True
                while True:
                    chunk = await bridge_reader.read(65536)
                    if not chunk:
                        break
                    # Forward immediately to HyperHDR before parsing so LED latency is unaffected.
                    up_writer.write(chunk)
                    await up_writer.drain()

                    if not parse_ok:
                        continue
                    frame_buf.extend(chunk)
                    while len(frame_buf) >= 4:
                        pkt_len = struct.unpack_from(">I", frame_buf, 0)[0]
                        if pkt_len <= 0 or pkt_len > 16 * 1024 * 1024:
                            parse_ok = False
                            frame_buf.clear()
                            break
                        if len(frame_buf) < 4 + pkt_len:
                            break
                        mv = memoryview(frame_buf)[4 : 4 + pkt_len]
                        extracted = self._extract_flatbuf_raw_image(mv)
                        del mv
                        del frame_buf[: 4 + pkt_len]
                        if extracted is not None:
                            w, h, rgb_bytes = extracted
                            self._video_tap_seq += 1
                            self._video_tap_latest_frame = (
                                self._video_tap_seq,
                                time.monotonic(),
                                w,
                                h,
                                rgb_bytes,
                            )
                            if self._video_tap_frame_event is not None:
                                self._video_tap_frame_event.set()

            async def _pump_upstream_to_bridge() -> None:
                while True:
                    reply = await up_reader.read(4096)
                    if not reply:
                        break
                    bridge_writer.write(reply)
                    await bridge_writer.drain()

            done, pending = await asyncio.wait(
                [
                    asyncio.create_task(_pump_bridge_to_upstream()),
                    asyncio.create_task(_pump_upstream_to_bridge()),
                ],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            await asyncio.gather(*pending, *done, return_exceptions=True)
        except (asyncio.CancelledError, ConnectionError, OSError, asyncio.TimeoutError):
            pass
        except Exception as e:
            self.host.logger.debug(f"[HyperLED] Video tap proxy connection ended: {e}")
        finally:
            if task is not None:
                self._video_tap_client_tasks.discard(task)
            for w_stream in (up_writer, bridge_writer):
                if w_stream is not None:
                    try:
                        w_stream.close()
                        await w_stream.wait_closed()
                    except Exception:
                        pass

    async def _video_tap_watchdog_loop(self) -> None:
        """Tear down the FlatBuffers video tap automatically once the picker stops polling."""
        try:
            while not getattr(self, "_shutting_down", False) and self._video_tap_active:
                await asyncio.sleep(1.0)
                if not self._video_tap_active:
                    break
                if (time.monotonic() - self._video_tap_last_poll_mono) > 3.5:
                    await self._stop_video_tap(restore_bridge=True)
                    break
        except asyncio.CancelledError:
            pass

    async def _ensure_video_tap_started(self) -> None:
        self._ensure_locks()
        self._ensure_video_tap_locks()
        async with self._video_tap_lock:
            self._video_tap_last_poll_mono = time.monotonic()
            if self._video_tap_active and self._video_tap_server is not None:
                return

            sock_path = self._resolve_private_ipc_dir() / "video-tap.sock"
            try:
                st = os.lstat(sock_path)
                if stat.S_ISSOCK(st.st_mode):
                    sock_path.unlink(missing_ok=True)
            except FileNotFoundError:
                pass

            uid, gid, _, _ = self._resolve_user_identity()
            srv = await asyncio.start_unix_server(
                self._handle_video_tap_client,
                path=str(sock_path),
            )
            try:
                os.chmod(sock_path, 0o600)
                if os.geteuid() == 0 and (uid != 0 or gid != 0):
                    os.chown(sock_path, uid, gid)
            except OSError as e:
                self.host.logger.debug(f"[HyperLED] chmod/chown video-tap.sock skipped: {e}")

            self._video_tap_server = srv
            self._video_tap_sock_path = str(sock_path)
            self._video_tap_active = True
            self._video_tap_latest_frame = None
            if self._video_tap_frame_event is not None:
                self._video_tap_frame_event.clear()

            if self._video_tap_watchdog_task is None or self._video_tap_watchdog_task.done():
                self._video_tap_watchdog_task = asyncio.create_task(
                    self._video_tap_watchdog_loop()
                )

            await self._send_bridge_ctl_socket(
                f"SET unix_sock={sock_path} dedup=0",
                timeout=2.0,
            )

    async def _stop_video_tap(self, restore_bridge: bool = True) -> None:
        self._ensure_video_tap_locks()
        if self._video_tap_lock is None:
            return
        async with self._video_tap_lock:
            was_active = self._video_tap_active or (self._video_tap_server is not None)
            self._video_tap_active = False
            if not was_active:
                return

            if (
                restore_bridge
                and not getattr(self, "_shutting_down", False)
                and getattr(self, "pipe_active", False)
                and self._bridge_process_alive()
            ):
                if self.config.get("connection_type") == "socket":
                    real_sock = self._get_active_flatbuf_socket_path()
                    await self._send_bridge_ctl_socket(
                        f"SET unix_sock={real_sock} dedup=auto",
                        timeout=1.5,
                    )
                else:
                    host = str(self.config.get("host") or "127.0.0.1").strip() or "127.0.0.1"
                    port = int(self.config.get("port", 19400))
                    await self._send_bridge_ctl_socket(
                        f"SET unix_sock=- host={host} port={port} dedup=auto",
                        timeout=1.5,
                    )

            watchdog = self._video_tap_watchdog_task
            self._video_tap_watchdog_task = None
            if watchdog is not None and watchdog is not asyncio.current_task() and not watchdog.done():
                watchdog.cancel()

            if self._video_tap_server is not None:
                self._video_tap_server.close()
                try:
                    await asyncio.wait_for(self._video_tap_server.wait_closed(), timeout=1.5)
                except Exception:
                    pass
                self._video_tap_server = None

            client_tasks = list(self._video_tap_client_tasks)
            self._video_tap_client_tasks.clear()
            for t in client_tasks:
                t.cancel()
            if client_tasks:
                await asyncio.gather(*client_tasks, return_exceptions=True)

            if self._video_tap_sock_path:
                try:
                    Path(self._video_tap_sock_path).unlink(missing_ok=True)
                except OSError:
                    pass
                self._video_tap_sock_path = ""

            self._video_tap_latest_frame = None
            if self._video_tap_frame_event is not None:
                self._video_tap_frame_event.clear()

    async def sample_live_video_frame(self, last_seq: int = 0) -> dict[str, Any]:
        """Frontend/Web RPC: sample the latest streamed FlatBuffers video frame as a PNG data URI."""
        daemon_ok = await self._can_use_hyperhdr_rpc()
        if not daemon_ok:
            await self._stop_video_tap(restore_bridge=True)
            return {
                "ok": False,
                "running": False,
                "bridge_running": False,
                "frame": None,
                "reason": "hyperhdr_stopped",
            }

        bridge_ok = await self.status_pipe()
        if not bridge_ok:
            await self._stop_video_tap(restore_bridge=False)
            return {
                "ok": False,
                "running": True,
                "bridge_running": False,
                "frame": None,
                "reason": "bridge_stopped",
            }

        await self._ensure_video_tap_started()
        self._video_tap_last_poll_mono = time.monotonic()

        if self._video_tap_latest_frame is None and self._video_tap_frame_event is not None:
            try:
                await asyncio.wait_for(self._video_tap_frame_event.wait(), timeout=0.35)
            except asyncio.TimeoutError:
                pass

        snap = self._video_tap_latest_frame
        if snap is None or (time.monotonic() - snap[1]) > 4.0:
            return {
                "ok": True,
                "running": True,
                "bridge_running": True,
                "frame": None,
                "reason": "waiting_for_frames",
            }

        seq, _, width, height, rgb_bytes = snap
        try:
            prev_seq = int(last_seq or 0)
        except (TypeError, ValueError):
            prev_seq = 0

        if prev_seq > 0 and prev_seq == seq:
            return {
                "ok": True,
                "running": True,
                "bridge_running": True,
                "unchanged": True,
                "seq": seq,
                "width": width,
                "height": height,
            }

        data_uri, out_w, out_h = await asyncio.to_thread(
            self._encode_rgb24_to_png_data_uri,
            rgb_bytes,
            width,
            height,
        )
        return {
            "ok": True,
            "running": True,
            "bridge_running": True,
            "unchanged": False,
            "seq": seq,
            "width": out_w,
            "height": out_h,
            "source_width": width,
            "source_height": height,
            "frame": data_uri,
        }

    async def stop_live_video_stream(self) -> dict[str, Any]:
        """Frontend/Web RPC: stop the on-demand video tap and restore direct bridge streaming."""
        await self._stop_video_tap(restore_bridge=True)
        return {"ok": True}
