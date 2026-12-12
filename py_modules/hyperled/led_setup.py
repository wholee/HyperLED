"""Native LED Hardware discovery, 2D perimeter layout, and RGB wizard mixin.

``LedSetupMixin`` is composed into ``Plugin`` in ``main.py`` and wraps
``hyperled_core`` so both the SteamOS Gaming Mode ``LED Hardware`` tab and the
Desktop/Browser Local Web UI can configure physical LED controllers and 2D
perimeter layouts directly over HyperHDR's loopback JSON-RPC (``:19444``)
without needing HyperHDR's retired ``:8090`` WebServer.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import decky

from hyperled_core import (
    DEFAULT_LAYOUT_PARAMS,
    NATIVE_HYPERHDR_IDENTIFY_DRIVERS,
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
                decky.logger.warning(f"[HyperLED] Failed reading {path}: {e}")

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
            if isinstance(value, bool):
                return int(prop_schema.get("default", 0) or 0)
            try:
                return int(round(float(value)))
            except (TypeError, ValueError):
                return prop_schema.get("default", 0)
        if stype == "number":
            if isinstance(value, bool):
                return float(prop_schema.get("default", 0.0) or 0.0)
            try:
                return float(value)
            except (TypeError, ValueError):
                return prop_schema.get("default", 0.0)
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

        prop_schemas: dict[str, dict[str, Any]] = {}
        if isinstance(schema_info, dict):
            root_props = schema_info.get("properties")
            if isinstance(root_props, dict):
                base_dev = root_props.get("device")
                if isinstance(base_dev, dict) and isinstance(base_dev.get("properties"), dict):
                    for k, ps in base_dev["properties"].items():
                        if isinstance(ps, dict):
                            prop_schemas[k] = ps
                            if "default" in ps:
                                merged[k] = ps["default"]
                alldevices = root_props.get("alldevices")
                if isinstance(alldevices, dict) and isinstance(alldevices.get(drv_type), dict):
                    drv_props = alldevices[drv_type].get("properties")
                    if isinstance(drv_props, dict):
                        for k, ps in drv_props.items():
                            if isinstance(ps, dict):
                                prop_schemas[k] = ps
                                if "default" in ps:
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
        if drv_type in ("wled", "ddp", "udpraw", "nanoleaf", "cololight") or "host" in device_cfg:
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

        if clean_type in ("wled", "ddp", "udpraw", "nanoleaf", "cololight") or (
            "host" in clean_params and str(clean_params.get("host") or "").strip()
        ):
            req_host = str(clean_params.get("host") or "").strip().lower()
            act_host = str(active_dev.get("host") or "").strip().lower()
            if not req_host or req_host != act_host:
                return False
            if clean_type in ("ddp", "udpraw") and clean_params.get("port") is not None:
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
                    except Exception as e:
                        decky.logger.debug(f"[HyperLED] get_led_hardware_state RPC read error: {e}")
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
                    decky.logger.debug(f"[HyperLED] get_led_hardware_state DB fallback error: {e}")

            layout_params = self._load_saved_layout_params(existing_led_count=len(leds))
            if not leds:
                leds = generate_led_layout(layout_params)["leds"]
            drivers = extract_driver_schemas(schema_info)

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

        # 3. Direct LAN blink for DDP / UDP-Raw (works even before saving)
        if clean_type in ("ddp", "udpraw"):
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
            decky.logger.debug(f"[HyperLED] LED direction chase interrupted: {e}")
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
            decky.logger.debug(f"[HyperLED] Single-LED blink interrupted: {e}")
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
