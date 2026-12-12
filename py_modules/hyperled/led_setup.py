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
from typing import Any

import decky

from hyperled_core import (
    DEFAULT_LAYOUT_PARAMS,
    WIZARD_PRIORITY,
    build_led_direction_test_payload,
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
                        srv_info = srv_resp.get("info") if isinstance(srv_resp, dict) else None
                        comps = srv_info.get("components") if isinstance(srv_info, dict) else None
                        if isinstance(comps, list):
                            for comp in comps:
                                if (
                                    isinstance(comp, dict)
                                    and str(comp.get("name") or "").upper() == "LEDDEVICE"
                                ):
                                    led_device_enabled = bool(comp.get("enabled", True))
                                    break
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
        """Frontend/Web RPC: blink/identify a target LED controller via ``leddevice/identify``."""
        clean_type = str(driver_type or "").strip().lower()
        if not clean_type:
            raise ValueError("Missing LED controller driver type")
        if not await self._can_use_hyperhdr_rpc():
            raise RuntimeError("Start HyperHDR first to blink/identify LEDs")

        clean_params = dict(params) if isinstance(params, dict) else {}

        def _identify() -> dict[str, Any]:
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

        return await asyncio.to_thread(_identify)

    async def save_led_hardware_config(
        self,
        device_cfg: dict[str, Any],
        layout_params: dict[str, Any],
    ) -> dict[str, Any]:
        """Frontend/Web RPC: validate, persist, and hot-apply ``device`` + ``leds`` layout."""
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
        payload = build_rgb_wizard_color_payload(stage, duration_ms=20000, tan=40)
        if not await self._can_use_hyperhdr_rpc():
            raise RuntimeError("HyperHDR is not running")

        def _send() -> bool:
            sock = self._open_rpc_socket(timeout=2.0)
            if sock is None:
                raise RuntimeError("Could not connect to HyperHDR JSON-RPC")
            try:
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

    async def test_led_layout_direction(self, total_leds: int) -> dict[str, Any]:
        """Frontend/Web RPC: highlight physical LED #1 (White) and #2-#4 direction tail (Cyan)."""
        payload = build_led_direction_test_payload(total_leds, duration_ms=8000, tan=41)
        if not await self._can_use_hyperhdr_rpc():
            raise RuntimeError("HyperHDR is not running")

        def _send() -> bool:
            sock = self._open_rpc_socket(timeout=2.0)
            if sock is None:
                raise RuntimeError("Could not connect to HyperHDR JSON-RPC")
            try:
                resp = self._rpc_call(sock, payload, expected_tan=41)
                return bool(resp.get("success", False))
            finally:
                sock.close()

        ok = await asyncio.to_thread(_send)
        if not ok:
            raise RuntimeError("HyperHDR rejected LED direction test pattern")
        return {"ok": True}

    async def stop_led_wizard_test(self) -> dict[str, Any]:
        """Frontend/Web RPC: clear priority-50 wizard/layout test colors if HyperHDR is running."""
        if not await self._can_use_hyperhdr_rpc():
            return {"ok": True}

        def _clear() -> bool:
            sock = self._open_rpc_socket(timeout=1.5)
            if sock is None:
                return False
            try:
                resp = self._rpc_call(
                    sock,
                    {"command": "clear", "priority": WIZARD_PRIORITY, "tan": 42},
                    expected_command="clear",
                    expected_tan=42,
                )
                return bool(resp.get("success", False))
            finally:
                sock.close()

        ok = await asyncio.to_thread(_clear)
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
