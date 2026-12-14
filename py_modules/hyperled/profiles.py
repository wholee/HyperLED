"""Per-game and Global ("default") HyperHDR profile management and state transitions.

This module defines :class:`ProfilesMixin`, mixed into the main Decky
``Plugin`` class (see ``main.py``). It owns:

- Validating, normalizing, and persisting per-game JSON profiles under
  ``settings_dir/games/<app_id>.json`` plus the master Global profile
  (``default.json``), which also stores the single global Startup
  (``foregroundEffect``) configuration.
- Seeding ``default.json`` from the active HyperHDR state before any custom
  per-game profile overrides it so exiting a game always has a clean baseline
  to restore.
- Granular diffing between HyperHDR's live in-memory RPC state
  (``_live_applied_state``) and its boot/SQLite-backed state
  (``_memory_db_state``) to minimize RPC traffic and avoid unnecessary daemon
  restarts.
- Applying profiles via live authenticated JSON-RPC (including ``config/setconfig``
  for persistent section parameters), and pre-staging profiles to SQLite only
  while HyperHDR is stopped.
- Coordinating Steam game launch/exit events (``on_game_state_changed``) under
  a strict lock hierarchy (``_game_state_lock`` -> ``_profile_apply_lock``).
"""

import asyncio
import json
import math
import os
import re
from pathlib import Path


from .constants import (
    ALLOWED_BLACKBORDER_MODES,
    ALLOWED_MAPPING_TYPES,
    ALLOWED_SMOOTHING_TYPES,
    ALLOWED_TEMP_SETTINGS,
    APP_ID_SAFE_RE,
    DEFAULT_CONFIG,
    DEFAULT_GAME_HYPERHDR_OPTIONS,
    EFFECT_NAME_ALIASES,
    FALLBACK_HYPERHDR_EFFECTS,
    MAX_HEIGHT,
    MAX_WIDTH,
)


class ProfilesMixin:
    """Plugin mixin for Global/per-game HyperHDR profiles and game lifecycle hooks."""

    # ---------------------------------------------------
    # Per-game & Default HyperHDR settings (JSON + RPC)
    # ---------------------------------------------------

    def _game_profile_path(self, app_id: str) -> Path:
        """Resolve ``<games_dir>/<app_id>.json`` after validating against path traversal."""
        clean_id = str(app_id).strip()
        if not APP_ID_SAFE_RE.match(clean_id):
            raise ValueError("Invalid game App ID")
        return self.games_dir / f"{clean_id}.json"

    @staticmethod
    def _default_sections() -> tuple[dict, dict, dict, dict, dict]:
        """Return fresh deep copies of the five default HyperHDR profile sections."""
        return (
            json.loads(json.dumps(DEFAULT_GAME_HYPERHDR_OPTIONS["color"])),
            json.loads(json.dumps(DEFAULT_GAME_HYPERHDR_OPTIONS["smoothing"])),
            json.loads(json.dumps(DEFAULT_GAME_HYPERHDR_OPTIONS["blackborderdetector"])),
            json.loads(json.dumps(DEFAULT_GAME_HYPERHDR_OPTIONS["foregroundEffect"])),
            json.loads(json.dumps(DEFAULT_GAME_HYPERHDR_OPTIONS["backgroundEffect"])),
        )

    @staticmethod
    def _clamp_float(raw, min_val: float, max_val: float, fallback: float) -> float:
        """Coerce ``raw`` to a finite float clamped to ``[min_val, max_val]``, rejecting bools."""
        if isinstance(raw, bool):
            return fallback
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return fallback
        if not math.isfinite(val):
            return fallback
        return round(max(min_val, min(max_val, val)), 6)

    @staticmethod
    def _effective_smoothing_restart_keys(sm_type: str) -> tuple[str, ...]:
        """Return the smoothing keys that require ``setconfig`` or a restart for ``sm_type``.

        Only parameters actually consumed by the selected HyperHDR interpolator
        are included, preventing spurious restarts when unused fields differ
        between profiles (e.g., ``stiffness``/``damping`` on a non-hybrid type).
        """
        keys = ["type", "updateFrequency", "antiFlickeringFilter", "continuousOutput"]
        if sm_type in ("YuvInterpolator", "RgbInterpolator", "HybridRgbInterpolator"):
            keys.append("smoothingFactor")
        if sm_type in ("HybridInterpolator", "HybridRgbInterpolator"):
            keys.extend(("stiffness", "damping"))
        if sm_type in ("YuvInterpolator", "HybridInterpolator"):
            keys.append("y_limit")
        return tuple(keys)

    @staticmethod
    def _clamp_int(raw, min_val: int, max_val: int, fallback: int) -> int:
        """Coerce ``raw`` to an int clamped to ``[min_val, max_val]``, rejecting bools."""
        if isinstance(raw, bool):
            return fallback
        try:
            val = int(round(float(raw)))
        except (TypeError, ValueError):
            return fallback
        return max(min_val, min(max_val, val))

    @staticmethod
    def _normalize_effect_name(raw, fallback: str) -> str:
        name = str(raw or "").strip()
        if not name:
            return fallback
        return EFFECT_NAME_ALIASES.get(name.lower(), name)

    @staticmethod
    def _normalize_mapping_type(raw) -> str:
        val = str(raw or "").strip()
        if val == "unicolor":
            return "unicolor_mean"
        if val in ALLOWED_MAPPING_TYPES:
            return val
        return "advanced"

    @staticmethod
    def _normalize_temperature_setting(raw) -> str:
        val = str(raw or "").strip().lower()
        if val == "d65":
            return "neutral"
        if val == "cool":
            return "cold"
        if val in ALLOWED_TEMP_SETTINGS:
            return val
        return "warm"

    @classmethod
    def _sanitize_color_config(cls, raw: dict | None) -> dict:
        def_color = cls._default_sections()[0]
        def_ch0 = def_color["channelAdjustment"][0]
        raw_color = raw if isinstance(raw, dict) else {}
        raw_ch = raw_color.get("channelAdjustment")
        raw_ch0 = (
            raw_ch[0]
            if isinstance(raw_ch, list) and raw_ch and isinstance(raw_ch[0], dict)
            else {}
        )

        ch0 = {
            "classic_config": bool(raw_ch0.get("classic_config", def_ch0["classic_config"])),
            "temperatureSetting": cls._normalize_temperature_setting(
                raw_ch0.get("temperatureSetting", def_ch0["temperatureSetting"])
            ),
            "temperatureRed": cls._clamp_float(raw_ch0.get("temperatureRed"), 0.0, 1.0, def_ch0["temperatureRed"]),
            "temperatureGreen": cls._clamp_float(raw_ch0.get("temperatureGreen"), 0.0, 1.0, def_ch0["temperatureGreen"]),
            "temperatureBlue": cls._clamp_float(raw_ch0.get("temperatureBlue"), 0.0, 1.0, def_ch0["temperatureBlue"]),
            "scaleOutput": cls._clamp_float(raw_ch0.get("scaleOutput"), 0.0, 2.0, def_ch0["scaleOutput"]),
            "gamma": cls._clamp_float(raw_ch0.get("gamma"), 0.1, 5.0, def_ch0["gamma"]),
            "luminanceGain": cls._clamp_float(raw_ch0.get("luminanceGain"), 0.0, 10.0, def_ch0["luminanceGain"]),
            "saturationGain": cls._clamp_float(raw_ch0.get("saturationGain"), 0.0, 10.0, def_ch0["saturationGain"]),
            "backlightThreshold": cls._clamp_float(raw_ch0.get("backlightThreshold"), 0.0, 1.0, def_ch0["backlightThreshold"]),
            "backlightColored": bool(raw_ch0.get("backlightColored", def_ch0["backlightColored"])),
            "powerLimit": cls._clamp_float(raw_ch0.get("powerLimit"), 0.0, 1.0, def_ch0["powerLimit"]),
        }
        for rgb_key in ("red", "green", "blue", "cyan", "magenta", "yellow", "white", "black"):
            raw_rgb = raw_ch0.get(rgb_key)
            fallback_rgb = def_ch0[rgb_key]
            if isinstance(raw_rgb, list) and len(raw_rgb) >= 3:
                ch0[rgb_key] = [
                    cls._clamp_int(raw_rgb[0], 0, 255, fallback_rgb[0]),
                    cls._clamp_int(raw_rgb[1], 0, 255, fallback_rgb[1]),
                    cls._clamp_int(raw_rgb[2], 0, 255, fallback_rgb[2]),
                ]
            else:
                ch0[rgb_key] = list(fallback_rgb)

        # Preserve any secondary LED channel adjustments untouched; HyperLED only edits channel 0.
        extra_channels = (
            raw_ch[1:] if isinstance(raw_ch, list) and len(raw_ch) > 1 else []
        )
        return {
            "imageToLedMappingType": cls._normalize_mapping_type(
                raw_color.get("imageToLedMappingType", def_color["imageToLedMappingType"])
            ),
            "sparse_processing": bool(
                raw_color.get("sparse_processing", def_color["sparse_processing"])
            ),
            "channelAdjustment": [ch0, *extra_channels],
        }

    @classmethod
    def _sanitize_smoothing_config(cls, raw: dict | None) -> dict:
        def_sm = cls._default_sections()[1]
        raw_sm = raw if isinstance(raw, dict) else {}
        sm_type = str(raw_sm.get("type") or "").strip()
        if sm_type not in ALLOWED_SMOOTHING_TYPES:
            sm_type = def_sm["type"]
        return {
            "enable": bool(raw_sm.get("enable", def_sm["enable"])),
            "type": sm_type,
            "time_ms": cls._clamp_int(raw_sm.get("time_ms"), 25, 5000, def_sm["time_ms"]),
            "updateFrequency": cls._clamp_float(raw_sm.get("updateFrequency"), 20.0, 200.0, def_sm["updateFrequency"]),
            "smoothingFactor": cls._clamp_float(raw_sm.get("smoothingFactor"), 0.0, 1.0, def_sm["smoothingFactor"]),
            "stiffness": cls._clamp_int(raw_sm.get("stiffness"), 0, 1000, def_sm["stiffness"]),
            "damping": cls._clamp_int(raw_sm.get("damping"), 0, 1000, def_sm["damping"]),
            "y_limit": cls._clamp_float(raw_sm.get("y_limit"), 0.0, 1.0, def_sm["y_limit"]),
            "antiFlickeringFilter": bool(raw_sm.get("antiFlickeringFilter", def_sm["antiFlickeringFilter"])),
            "continuousOutput": bool(raw_sm.get("continuousOutput", def_sm["continuousOutput"])),
        }

    @classmethod
    def _sanitize_blackborder_config(cls, raw: dict | None) -> dict:
        def_bb = cls._default_sections()[2]
        raw_bb = raw if isinstance(raw, dict) else {}
        mode = str(raw_bb.get("mode") or "").strip()
        if mode not in ALLOWED_BLACKBORDER_MODES:
            mode = def_bb["mode"]
        return {
            "enable": bool(raw_bb.get("enable", def_bb["enable"])),
            "threshold": cls._clamp_int(raw_bb.get("threshold"), 0, 100, def_bb["threshold"]),
            "unknownFrameCnt": cls._clamp_int(raw_bb.get("unknownFrameCnt"), 0, 3000, def_bb["unknownFrameCnt"]),
            "borderFrameCnt": cls._clamp_int(raw_bb.get("borderFrameCnt"), 0, 300, def_bb["borderFrameCnt"]),
            "maxInconsistentCnt": cls._clamp_int(raw_bb.get("maxInconsistentCnt"), 0, 100, def_bb["maxInconsistentCnt"]),
            "blurRemoveCnt": cls._clamp_int(raw_bb.get("blurRemoveCnt"), 0, 20, def_bb["blurRemoveCnt"]),
            "mode": mode,
        }

    @classmethod
    def _merge_sections(cls, data: dict) -> tuple[dict, dict, dict, dict]:
        color = cls._sanitize_color_config(data.get("color") if isinstance(data.get("color"), dict) else None)
        smoothing = cls._sanitize_smoothing_config(data.get("smoothing") if isinstance(data.get("smoothing"), dict) else None)
        bb = cls._sanitize_blackborder_config(
            data.get("blackborderdetector")
            if isinstance(data.get("blackborderdetector"), dict)
            else None
        )
        bg = (
            cls._sanitize_background_effect(data["backgroundEffect"])
            if isinstance(data.get("backgroundEffect"), dict)
            else cls._default_sections()[4]
        )
        return color, smoothing, bb, bg

    @classmethod
    def _sanitize_background_effect(cls, raw: dict) -> dict:
        raw_rgb = raw.get("color")
        rgb = (
            [
                cls._clamp_int(raw_rgb[0], 0, 255, 255),
                cls._clamp_int(raw_rgb[1], 0, 255, 138),
                cls._clamp_int(raw_rgb[2], 0, 255, 0),
            ]
            if isinstance(raw_rgb, list) and len(raw_rgb) >= 3
            else [255, 138, 0]
        )
        eff_type = "color" if raw.get("type") == "color" else "effect"
        eff_name = cls._normalize_effect_name(raw.get("effect"), "Warm mood blobs")
        return {
            "enable": bool(raw.get("enable", False)),
            "type": eff_type,
            "effect": eff_name,
            "color": rgb,
        }

    @classmethod
    def _sanitize_foreground_effect(cls, raw: dict) -> dict:
        raw_rgb = raw.get("color")
        rgb = (
            [
                cls._clamp_int(raw_rgb[0], 0, 255, 0),
                cls._clamp_int(raw_rgb[1], 0, 255, 0),
                cls._clamp_int(raw_rgb[2], 0, 255, 255),
            ]
            if isinstance(raw_rgb, list) and len(raw_rgb) >= 3
            else [0, 0, 255]
        )
        eff_type = "color" if raw.get("type") == "color" else "effect"
        eff_name = cls._normalize_effect_name(raw.get("effect"), "Rainbow swirl fast")
        try:
            raw_dur = int(round(float(raw.get("duration_ms", 3000))))
        except (TypeError, ValueError):
            raw_dur = 3000
        duration_ms = 3000 if raw_dur <= 0 else min(15000, raw_dur)
        return {
            "enable": bool(raw.get("enable", False)),
            "type": eff_type,
            "effect": eff_name,
            "color": rgb,
            "duration_ms": duration_ms,
        }


    def _is_hdr_option_enabled(self) -> bool:
        return bool(self.config.get("show_hdr_option", False))

    def _is_auto_hdr_enabled(self) -> bool:
        return bool(self.config.get("auto_hdr", True))

    @staticmethod
    def _empty_profile_match() -> dict:
        return {
            "steam_app_ids": [],
            "executables": [],
            "wm_classes": [],
            "mpris_players": [],
        }

    @classmethod
    def _sanitize_profile_match(cls, raw: dict | None, app_id: str = "") -> dict:
        """Sanitize optional auto-activation match rules for a profile."""
        if str(app_id or "").strip() == "default":
            return cls._empty_profile_match()
        src = raw if isinstance(raw, dict) else {}

        def _clean_list(key: str, *, lower: bool = False, steam_id: bool = False) -> list[str]:
            items = src.get(key)
            if isinstance(items, str):
                items = [part for part in re.split(r"[,\n;]+", items)]
            if not isinstance(items, list):
                return []
            out: list[str] = []
            seen: set[str] = set()
            for raw_item in items:
                val = str(raw_item or "").strip()
                if not val or len(val) > 128:
                    continue
                if steam_id:
                    if not APP_ID_SAFE_RE.match(val):
                        continue
                if lower:
                    val = val.lower()
                if val not in seen:
                    seen.add(val)
                    out.append(val)
                    if len(out) >= 32:
                        break
            return out

        return {
            "steam_app_ids": _clean_list("steam_app_ids", steam_id=True),
            "executables": _clean_list("executables", lower=True),
            "wm_classes": _clean_list("wm_classes", lower=True),
            "mpris_players": _clean_list("mpris_players", lower=True),
        }

    @classmethod
    def _effective_profile_match(cls, app_id: str, raw_match: dict | None) -> dict:
        """Return effective match rules, preserving implicit numeric Steam App ID matching."""
        clean_id = str(app_id or "").strip()
        if clean_id == "default":
            return cls._empty_profile_match()
        sanitized = cls._sanitize_profile_match(raw_match, app_id=clean_id)
        if (
            raw_match is None
            and clean_id.isdigit()
            and clean_id not in sanitized["steam_app_ids"]
        ):
            sanitized["steam_app_ids"].insert(0, clean_id)
        return sanitized

    @staticmethod
    def _has_profile_match_rules(match_cfg: dict | None) -> bool:
        if not isinstance(match_cfg, dict):
            return False
        return any(
            bool(match_cfg.get(k))
            for k in ("steam_app_ids", "executables", "wm_classes", "mpris_players")
        )

    def _slugify_profile_id(self, name: str) -> str:
        """Convert a human-readable profile name into a unique safe profile ID slug."""
        raw = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(name or "").strip().lower()).strip("-_")
        base = raw[:48] if raw else "profile"
        if base == "default":
            base = "profile"
        candidate = base
        idx = 2
        while (self.games_dir / f"{candidate}.json").exists() or candidate == "default":
            suffix = f"-{idx}"
            candidate = f"{base[: 64 - len(suffix)]}{suffix}"
            idx += 1
        return candidate

    def _find_profile_for_steam_app_id(self, steam_app_id: str) -> str | None:
        """Resolve a saved profile ID matching ``steam_app_id`` (direct file or match rule)."""
        clean_id = str(steam_app_id or "").strip()
        if not clean_id or clean_id == "default" or not APP_ID_SAFE_RE.match(clean_id):
            return None
        direct_path = self._game_profile_path(clean_id)
        if direct_path.is_file():
            try:
                data = json.loads(direct_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    eff = self._effective_profile_match(clean_id, data.get("match"))
                    if "match" not in data or clean_id in eff["steam_app_ids"]:
                        return clean_id
            except Exception:
                return clean_id
        for entry in sorted(self.games_dir.glob("*.json")):
            pid = entry.stem
            if pid == "default" or not APP_ID_SAFE_RE.match(pid):
                continue
            try:
                data = json.loads(entry.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                eff = self._effective_profile_match(pid, data.get("match"))
                if clean_id in eff["steam_app_ids"]:
                    return pid
            except Exception:
                continue
        return None

    def _resolve_active_profile_id(self) -> str:
        """Return the currently active saved profile ID, or ``'default'``."""
        pinned = str(getattr(self, "_manual_pinned_profile", "") or "").strip()
        if pinned == "default":
            return "default"
        if (
            pinned
            and APP_ID_SAFE_RE.match(pinned)
            and self._game_profile_path(pinned).is_file()
        ):
            return pinned
        applied = str(self._active_applied_profile or "").strip()
        if applied == "default":
            return "default"
        if (
            applied
            and APP_ID_SAFE_RE.match(applied)
            and self._game_profile_path(applied).is_file()
        ):
            return applied
        active_game = str(self._active_game_app_id or "").strip()
        if (
            active_game
            and active_game != "default"
            and APP_ID_SAFE_RE.match(active_game)
            and self._game_profile_path(active_game).is_file()
        ):
            return active_game
        return "default"

    def _wants_hdr_tonemapping_for_profile(self, app_id: str, profile_hdr: bool) -> bool:
        """Return True if HDR-to-SDR tone-mapping should activate when receiving an HDR signal.

        Global profile (``'default'``) is governed exclusively by ``auto_hdr``.
        Saved custom game profiles override ``auto_hdr`` when ``show_hdr_option``
        is enabled; when ``show_hdr_option`` is disabled, ``auto_hdr`` governs
        all profiles.
        """
        if str(app_id or "default") != "default" and self._is_hdr_option_enabled():
            return bool(profile_hdr)
        return self._is_auto_hdr_enabled()

    def _desired_active_hdr_tonemapping(self) -> bool:
        """Return True if the currently active profile wants HDR tone-mapping on HDR signals."""
        prof_id = self._resolve_active_profile_id()
        if prof_id != "default" and self._is_hdr_option_enabled():
            try:
                path = self._game_profile_path(prof_id)
                if path.is_file():
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        return bool(data.get("hdr", self._is_auto_hdr_enabled()))
            except Exception:
                pass
        return self._is_auto_hdr_enabled()

    async def _sync_hdr_from_bridge_signal(self, bridge_hdr: bool | None = None) -> None:
        """Synchronize HDR tone-mapping back and forth between ``hyperled-bridge`` and HyperHDR.

        Called whenever ``hyperled-bridge`` reports an HDR/SDR signal transition
        or when ``auto_hdr`` / ``show_hdr_option`` changes:
        - Ensures ``hyperled-bridge`` is in the desired ``HDR`` mode
          (``passthrough`` when HyperHDR's live 3D LUT is used, or ``auto``/``off``
          GLES2 shader tone-mapping on unpatched/remote targets).
        - Toggles HyperHDR's live ``videomodehdr`` + ``HDR`` component when
          server-side LUT tone-mapping is active, falling back to bridge GLES2
          shader tone-mapping (``HDR auto``) if the remote server rejects ``videomodehdr``.
        """
        self._ensure_locks()
        if bridge_hdr is not None:
            self._bridge_hdr_detected = bool(bridge_hdr)

        async with self._profile_apply_lock:
            active_id = self._resolve_active_profile_id()
            raw_profile = await self.get_game_profile(active_id)
            target = self._normalize_profile_dict(raw_profile)
            led_enabled = bool(target["enabled"])
            wants_hdr = self._wants_hdr_tonemapping_for_profile(
                target["app_id"], target["hdr"]
            )
            desired_hdr = bool(wants_hdr and self._bridge_hdr_detected)

            desired_bridge_mode = self._desired_bridge_hdr_mode(wants_hdr=wants_hdr)
            if self._bridge_process_alive():
                await self._send_bridge_ctl_socket(f"HDR {desired_bridge_mode}", timeout=2.0)

            if not led_enabled or not self._can_hyperhdr_live_lut_hdr():
                return
            if not await self._can_use_hyperhdr_rpc():
                return

            state_key = self._current_hyperhdr_state_key()
            if state_key != self._hyperhdr_state_key or self._live_applied_state is None:
                init_state = await asyncio.to_thread(self._read_active_hyperhdr_state_rpc)
                if init_state is not None:
                    self._live_applied_state, self._memory_db_state = init_state
                    self._hyperhdr_state_key = state_key

            cur_live_hdr = (
                bool(self._live_applied_state.get("hdr", False))
                if isinstance(self._live_applied_state, dict)
                else None
            )
            if cur_live_hdr is not None and cur_live_hdr == desired_hdr:
                return

            ok = await asyncio.to_thread(self._set_hyperhdr_live_hdr_rpc, desired_hdr)
            if ok:
                if isinstance(self._live_applied_state, dict):
                    self._live_applied_state["hdr"] = desired_hdr
                self.host.logger.info(
                    f"[HyperLED] Synced live HyperHDR HDR tone-mapping -> {desired_hdr} "
                    f"(profile={active_id}, wants_hdr={wants_hdr}, bridge_hdr={self._bridge_hdr_detected})"
                )
            elif desired_hdr and self._bridge_process_alive():
                self.host.logger.info(
                    "[HyperLED] HyperHDR live videomodehdr unavailable; falling back to bridge GLES2 HDR tone-mapping"
                )
                await self._send_bridge_ctl_socket("HDR auto", timeout=2.0)

    def _sanitize_capture_resolution(
        self,
        raw_width,
        raw_height,
        fallback_width: int | None = None,
        fallback_height: int | None = None,
    ) -> tuple[int, int]:
        fb_w = (
            int(fallback_width)
            if fallback_width is not None
            else int(self.config.get("width", DEFAULT_CONFIG["width"]))
        )
        fb_h = (
            int(fallback_height)
            if fallback_height is not None
            else int(self.config.get("height", DEFAULT_CONFIG["height"]))
        )
        try:
            w = self._parse_int(raw_width, 1, MAX_WIDTH, "Capture Width")
        except (TypeError, ValueError):
            w = fb_w
        try:
            h = self._parse_int(raw_height, 1, MAX_HEIGHT, "Capture Height")
        except (TypeError, ValueError):
            h = fb_h
        return w, h

    def _extract_profile_capture_resolution(
        self,
        data: dict | None,
        fallback_width: int | None = None,
        fallback_height: int | None = None,
    ) -> tuple[int, int]:
        if isinstance(data, dict):
            return self._sanitize_capture_resolution(
                data.get("capture_width"),
                data.get("capture_height"),
                fallback_width,
                fallback_height,
            )
        return self._sanitize_capture_resolution(
            None, None, fallback_width, fallback_height
        )

    def _get_effective_capture_resolution(self) -> tuple[int, int]:
        """Resolve the bridge capture resolution using the active profile fallback chain.

        When ``per_profile_capture_resolution`` is disabled, returns the global
        ``settings.json`` width/height directly. Otherwise resolves:
        active game profile -> Global profile (``default.json``) -> ``settings.json``.
        """
        fallback_w = int(self.config.get("width", DEFAULT_CONFIG["width"]))
        fallback_h = int(self.config.get("height", DEFAULT_CONFIG["height"]))
        if not self.config.get("per_profile_capture_resolution", False):
            return fallback_w, fallback_h

        default_data = self._read_default_profile_raw()
        global_w, global_h = self._extract_profile_capture_resolution(
            default_data, fallback_w, fallback_h
        )

        active_id = self._resolve_active_profile_id()
        if active_id and active_id != "default" and APP_ID_SAFE_RE.match(active_id):
            game_path = self._game_profile_path(active_id)
            if game_path.is_file():
                try:
                    game_data = json.loads(game_path.read_text(encoding="utf-8"))
                    if isinstance(game_data, dict):
                        return self._extract_profile_capture_resolution(
                            game_data, global_w, global_h
                        )
                except Exception as e:
                    self.host.logger.warning(
                        f"[HyperLED] Failed reading capture resolution from {game_path}: {e}"
                    )

        return global_w, global_h

    def _normalize_profile_dict(self, profile: dict) -> dict:
        cap_w, cap_h = self._extract_profile_capture_resolution(profile)
        app_id_clean = str(profile.get("app_id") or "default")
        return {
            "app_id": app_id_clean,
            "name": str(profile.get("name") or "Global profile"),
            "enabled": profile.get("enabled", True) is not False,
            "hdr": (
                False
                if app_id_clean == "default"
                else bool(profile.get("hdr", self._is_auto_hdr_enabled()))
            ),
            "capture_width": cap_w,
            "capture_height": cap_h,
            "color": self._sanitize_color_config(
                profile.get("color") if isinstance(profile.get("color"), dict) else None
            ),
            "smoothing": self._sanitize_smoothing_config(
                profile.get("smoothing") if isinstance(profile.get("smoothing"), dict) else None
            ),
            "blackborderdetector": self._sanitize_blackborder_config(
                profile.get("blackborderdetector")
                if isinstance(profile.get("blackborderdetector"), dict)
                else None
            ),
            "backgroundEffect": (
                self._sanitize_background_effect(profile["backgroundEffect"])
                if isinstance(profile.get("backgroundEffect"), dict)
                else self._default_sections()[4]
            ),
        }

    def _compute_profile_diff(
        self,
        prev_live: dict | None,
        prev_mem: dict | None,
        target: dict,
        runtime_hdr: bool | None = None,
    ) -> dict:
        """Compute granular live-RPC and DB/restart diffs between active state and ``target``.

        HyperLED tracks two snapshots of HyperHDR's state:
        - ``prev_live`` (``_live_applied_state``): settings currently active in
          HyperHDR via live JSON-RPC commands (LED power, color adjustments,
          smoothing enable/time_ms, blackborder enable, background effect, live HDR).
        - ``prev_mem`` (``_memory_db_state``): settings HyperHDR booted with or
          persisted in SQLite that cannot be changed via lightweight live RPC
          commands alone (``boot_hdr_tone_mapping``, ``sparse_processing``,
          smoothing interpolator parameters, blackborder thresholds/counts).

        When ``target["enabled"]`` is False, all sub-section diffs are suppressed
        so turning LEDs off only toggles the LED component without triggering DB
        writes or daemon restarts. Similarly, disabled smoothing/blackborder
        sections short-circuit their parameter diffs.
        """
        target_enabled = bool(target.get("enabled", True))
        if not target_enabled:
            led_changed = prev_live is None or prev_live.get("enabled", True) is not False
            return {
                "any_changed": led_changed,
                "changed_labels": ["enabled"] if led_changed else [],
                "led_enabled_changed": led_changed,
                "hdr_changed": False,
                "hdr_live_changed": False,
                "hdr_db_changed": False,
                "hdr_restart_changed": False,
                "mapping_changed": False,
                "adjustment_changed": False,
                "sparse_changed": False,
                "color_changed": False,
                "sm_enable_changed": False,
                "sm_time_changed": False,
                "sm_restart_changed": False,
                "smoothing_changed": False,
                "bb_enable_changed": False,
                "bb_restart_changed": False,
                "bb_changed": False,
                "bg_live_changed": False,
                "bg_db_changed": False,
                "restart_needed_if_no_setconfig": False,
            }

        led_changed = prev_live is None or prev_live.get("enabled", True) is False
        t_live_hdr = bool(runtime_hdr) if runtime_hdr is not None else bool(target["hdr"])
        hdr_live_changed = prev_live is None or t_live_hdr != bool(prev_live.get("hdr", False))
        # Local bundled HyperHDR toggles 3D LUT tone-mapping live via videomodehdr,
        # so keep SQLite flatbufServer.hdrToneMapping=false at rest and clear any
        # legacy true value once when runtime HDR is off.
        hdr_db_changed = bool(
            not t_live_hdr
            and self._is_local_host(self.config.get("host", "127.0.0.1"))
            and isinstance(prev_mem, dict)
            and bool(prev_mem.get("db_hdr_tone_mapping", False))
        )
        hdr_restart_changed = False
        hdr_changed = hdr_live_changed or hdr_db_changed

        t_color = target["color"]
        p_color = prev_live.get("color") if isinstance(prev_live, dict) else None
        mapping_changed = (
            not isinstance(p_color, dict)
            or t_color["imageToLedMappingType"] != p_color.get("imageToLedMappingType")
        )
        adjustment_changed = (
            not isinstance(p_color, dict)
            or t_color["channelAdjustment"] != p_color.get("channelAdjustment")
        )
        ref_sparse = (
            prev_mem.get("sparse_processing")
            if isinstance(prev_mem, dict) and "sparse_processing" in prev_mem
            else (p_color.get("sparse_processing") if isinstance(p_color, dict) else None)
        )
        sparse_changed = (
            ref_sparse is None or bool(t_color["sparse_processing"]) != bool(ref_sparse)
        )
        color_changed = mapping_changed or adjustment_changed or sparse_changed

        t_sm = target["smoothing"]
        p_sm = prev_live.get("smoothing") if isinstance(prev_live, dict) else None
        m_sm = (
            prev_mem.get("smoothing")
            if isinstance(prev_mem, dict) and isinstance(prev_mem.get("smoothing"), dict)
            else p_sm
        )
        sm_enable_changed = (
            not isinstance(p_sm, dict)
            or bool(t_sm["enable"]) != bool(p_sm.get("enable"))
        )
        if not t_sm["enable"]:
            sm_time_changed = False
            sm_restart_changed = False
        else:
            sm_time_changed = (
                not isinstance(p_sm, dict)
                or int(t_sm["time_ms"]) != int(p_sm.get("time_ms", -1))
            )
            eff_sm_keys = self._effective_smoothing_restart_keys(str(t_sm["type"]))
            sm_restart_changed = not isinstance(m_sm, dict) or any(
                t_sm.get(k) != m_sm.get(k) for k in eff_sm_keys
            )
        smoothing_changed = sm_enable_changed or sm_time_changed or sm_restart_changed

        t_bb = target["blackborderdetector"]
        p_bb = prev_live.get("blackborderdetector") if isinstance(prev_live, dict) else None
        m_bb = (
            prev_mem.get("blackborderdetector")
            if isinstance(prev_mem, dict) and isinstance(prev_mem.get("blackborderdetector"), dict)
            else p_bb
        )
        bb_enable_changed = (
            not isinstance(p_bb, dict)
            or bool(t_bb["enable"]) != bool(p_bb.get("enable"))
        )
        if not t_bb["enable"]:
            bb_restart_changed = False
        else:
            bb_keys = (
                "mode",
                "threshold",
                "unknownFrameCnt",
                "borderFrameCnt",
                "maxInconsistentCnt",
                "blurRemoveCnt",
            )
            bb_restart_changed = not isinstance(m_bb, dict) or any(
                t_bb.get(k) != m_bb.get(k) for k in bb_keys
            )
        bb_changed = bb_enable_changed or bb_restart_changed

        t_bg = target["backgroundEffect"]
        p_bg = prev_live.get("backgroundEffect") if isinstance(prev_live, dict) else None
        prev_bg_priority_active = bool(
            prev_live.get("bg_priority_active", bool(isinstance(p_bg, dict) and p_bg.get("enable")))
            if isinstance(prev_live, dict)
            else False
        )
        if t_bg["enable"]:
            bg_live_changed = (
                not prev_bg_priority_active
                or not isinstance(p_bg, dict)
                or t_bg != p_bg
            )
        else:
            bg_live_changed = prev_bg_priority_active or (prev_live is None)
        bg_db_changed = (
            (not isinstance(p_bg, dict) or t_bg != p_bg)
            if (t_bg["enable"] or (isinstance(p_bg, dict) and p_bg.get("enable")))
            else False
        )

        changed_labels: list[str] = []
        if led_changed:
            changed_labels.append("enabled")
        if hdr_changed:
            changed_labels.append("hdr")
        if mapping_changed:
            changed_labels.append("color.imageToLedMappingType")
        if adjustment_changed:
            changed_labels.append("color.channelAdjustment")
        if sparse_changed:
            changed_labels.append("color.sparse_processing")
        if sm_enable_changed:
            changed_labels.append("smoothing.enable")
        if sm_time_changed:
            changed_labels.append("smoothing.time_ms")
        if sm_restart_changed:
            changed_labels.append("smoothing.params")
        if bb_enable_changed:
            changed_labels.append("blackborderdetector.enable")
        if bb_restart_changed:
            changed_labels.append("blackborderdetector.params")
        if bg_live_changed or bg_db_changed:
            changed_labels.append("backgroundEffect")

        restart_needed = bool(
            hdr_restart_changed or sparse_changed or sm_restart_changed or bb_restart_changed
        )
        return {
            "any_changed": bool(changed_labels),
            "changed_labels": changed_labels,
            "led_enabled_changed": led_changed,
            "hdr_changed": hdr_changed,
            "hdr_live_changed": hdr_live_changed,
            "hdr_db_changed": hdr_db_changed,
            "hdr_restart_changed": hdr_restart_changed,
            "mapping_changed": mapping_changed,
            "adjustment_changed": adjustment_changed,
            "sparse_changed": sparse_changed,
            "color_changed": color_changed,
            "sm_enable_changed": sm_enable_changed,
            "sm_time_changed": sm_time_changed,
            "sm_restart_changed": sm_restart_changed,
            "smoothing_changed": smoothing_changed,
            "bb_enable_changed": bb_enable_changed,
            "bb_restart_changed": bb_restart_changed,
            "bb_changed": bb_changed,
            "bg_live_changed": bg_live_changed,
            "bg_db_changed": bg_db_changed,
            "restart_needed_if_no_setconfig": restart_needed,
        }

    @staticmethod
    def _merge_live_applied_state(
        prev_live: dict | None,
        target: dict,
        bg_priority_active: bool,
    ) -> dict:
        """Produce the updated ``_live_applied_state`` snapshot after applying ``target``.

        For sections that were disabled in ``target`` (LEDs off, smoothing off,
        blackborder off, background effect off), retains the prior live
        sub-parameters because HyperLED did not push those unused parameters to
        HyperHDR. This keeps subsequent diffs accurate if the feature is later
        re-enabled with different parameters.
        """
        if not target.get("enabled", True):
            if isinstance(prev_live, dict):
                return {**prev_live, "enabled": False}
            return {
                "enabled": False,
                "hdr": bool(target.get("hdr", False)),
                "color": json.loads(json.dumps(target["color"])),
                "smoothing": json.loads(json.dumps(target["smoothing"])),
                "blackborderdetector": json.loads(json.dumps(target["blackborderdetector"])),
                "backgroundEffect": json.loads(json.dumps(target["backgroundEffect"])),
                "bg_priority_active": False,
            }

        prev_sm = prev_live.get("smoothing") if isinstance(prev_live, dict) else None
        next_sm = (
            target["smoothing"]
            if target["smoothing"].get("enable", True) or not isinstance(prev_sm, dict)
            else {**prev_sm, "enable": False}
        )
        prev_bb = prev_live.get("blackborderdetector") if isinstance(prev_live, dict) else None
        next_bb = (
            target["blackborderdetector"]
            if target["blackborderdetector"].get("enable", True) or not isinstance(prev_bb, dict)
            else {**prev_bb, "enable": False}
        )
        prev_bg = prev_live.get("backgroundEffect") if isinstance(prev_live, dict) else None
        next_bg = (
            target["backgroundEffect"]
            if target["backgroundEffect"].get("enable", False) or not isinstance(prev_bg, dict)
            else {**prev_bg, "enable": False}
        )
        return {
            "enabled": True,
            "hdr": bool(target["hdr"]),
            "color": json.loads(json.dumps(target["color"])),
            "smoothing": json.loads(json.dumps(next_sm)),
            "blackborderdetector": json.loads(json.dumps(next_bb)),
            "backgroundEffect": json.loads(json.dumps(next_bg)),
            "bg_priority_active": bool(bg_priority_active),
        }

    def _ensure_default_profile_exists(self) -> None:
        """Seed Global profile (``default.json``) before custom game profiles override active settings.

        Uses double-checked locking with ``_default_profile_lock`` (a
        ``threading.Lock``, since this runs in ``asyncio.to_thread`` workers) and
        writes atomically via ``.tmp`` + ``os.replace``. Captures the baseline
        from ``_live_applied_state`` when already on the default profile, or
        queries HyperHDR over RPC, falling back to hardcoded defaults if offline.
        """
        path = self._game_profile_path("default")
        if path.is_file():
            return
        with self._default_profile_lock:
            if path.is_file():
                return
            if (
                isinstance(self._live_applied_state, dict)
                and self._active_applied_profile in ("", "default")
            ):
                color_cfg = json.loads(json.dumps(self._live_applied_state["color"]))
                smoothing_cfg = json.loads(json.dumps(self._live_applied_state["smoothing"]))
                bb_cfg = json.loads(json.dumps(self._live_applied_state["blackborderdetector"]))
                bg_cfg = json.loads(json.dumps(self._live_applied_state["backgroundEffect"]))
                enabled_val = self._live_applied_state.get("enabled", True) is not False
                fg_cfg = self._default_sections()[3]
            else:
                rpc_sections = self._read_active_hyperhdr_sections_rpc()
                if rpc_sections is not None:
                    color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg, _ = rpc_sections
                else:
                    color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg = self._default_sections()
                enabled_val = True

            payload = {
                "app_id": "default",
                "name": "Global profile",
                "enabled": bool(enabled_val),
                "hdr": False,
                "capture_width": int(self.config.get("width", DEFAULT_CONFIG["width"])),
                "capture_height": int(self.config.get("height", DEFAULT_CONFIG["height"])),
                "color": color_cfg,
                "smoothing": smoothing_cfg,
                "blackborderdetector": bb_cfg,
                "backgroundEffect": bg_cfg,
                "foregroundEffect": fg_cfg,
            }
            tmp_file = path.with_suffix(".tmp")
            try:
                tmp_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                self._chown_to_user(tmp_file)
                os.replace(tmp_file, path)
                self.host.logger.debug(f"[HyperLED] Seeded baseline Global profile at {path}")
            except Exception as e:
                tmp_file.unlink(missing_ok=True)
                self.host.logger.warning(f"[HyperLED] Failed seeding baseline Global profile: {e}")

    async def get_available_effects(self) -> list[str]:
        """Return available HyperHDR effect names from serverinfo or fallback list (excluding 'Music:' effects)."""
        def _fetch() -> list[str]:
            sock = self._open_rpc_socket()
            if sock is not None:
                try:
                    resp = self._rpc_call(
                        sock,
                        {"command": "serverinfo", "tan": 1},
                        expected_command="serverinfo",
                        expected_tan=1,
                    )
                    info = resp.get("info") if isinstance(resp, dict) else None
                    effects = info.get("effects") if isinstance(info, dict) else None
                    if isinstance(effects, list):
                        names: list[str] = []
                        for item in effects:
                            raw_name = (
                                str(item["name"]).strip()
                                if isinstance(item, dict) and item.get("name")
                                else str(item).strip()
                                if isinstance(item, str)
                                else ""
                            )
                            if raw_name and not raw_name.lower().startswith("music:"):
                                names.append(raw_name)
                        if names:
                            return sorted(set(names), key=str.lower)
                except Exception:
                    pass
                finally:
                    sock.close()
            return [
                name
                for name in FALLBACK_HYPERHDR_EFFECTS
                if not name.lower().startswith("music:")
            ]

        return await asyncio.to_thread(_fetch)

    def _read_default_profile_raw(self) -> dict | None:
        default_path = self.games_dir / "default.json"
        if not default_path.is_file():
            return None
        try:
            data = json.loads(default_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _extract_master_foreground_effect(self, default_data: dict | None = None) -> dict:
        data = default_data if default_data is not None else self._read_default_profile_raw()
        if isinstance(data, dict) and isinstance(data.get("foregroundEffect"), dict):
            return self._sanitize_foreground_effect(data["foregroundEffect"])
        return self._default_sections()[3]

    def _get_master_foreground_effect(self) -> dict:
        """Read startup effect from default.json or defaults."""
        return self._extract_master_foreground_effect()

    def _save_master_foreground_effect(self, clean_fg: dict) -> None:
        """Persist startup effect onto default.json while preserving all other profile fields."""
        path = self._game_profile_path("default")
        with self._default_profile_lock:
            existing = self._read_default_profile_raw()
            if isinstance(existing, dict):
                payload = dict(existing)
                payload["app_id"] = "default"
                payload["name"] = str(payload.get("name") or "Global profile").strip() or "Global profile"
                payload["foregroundEffect"] = clean_fg
            else:
                rpc_sections = self._read_active_hyperhdr_sections_rpc()
                if rpc_sections is not None:
                    color_cfg, smoothing_cfg, bb_cfg, _, bg_cfg, _ = rpc_sections
                else:
                    color_cfg, smoothing_cfg, bb_cfg, _, bg_cfg = self._default_sections()
                payload = {
                    "app_id": "default",
                    "name": "Global profile",
                    "enabled": True,
                    "hdr": False,
                    "capture_width": int(self.config.get("width", DEFAULT_CONFIG["width"])),
                    "capture_height": int(self.config.get("height", DEFAULT_CONFIG["height"])),
                    "color": color_cfg,
                    "smoothing": smoothing_cfg,
                    "blackborderdetector": bb_cfg,
                    "backgroundEffect": bg_cfg,
                    "foregroundEffect": clean_fg,
                }

            tmp_file = path.with_suffix(".tmp")
            try:
                tmp_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                self._chown_to_user(tmp_file)
                os.replace(tmp_file, path)
                self.host.logger.debug(f"[HyperLED] Saved startup effect to {path}")
            except Exception as e:
                tmp_file.unlink(missing_ok=True)
                self.host.logger.error(f"[HyperLED] Failed saving startup effect to {path}: {e}")
                raise Exception(f"Failed saving startup effect: {e}")


    async def get_active_profile_id(self) -> str:
        """Frontend RPC: return the currently active profile ID (``'default'`` or profile ID)."""
        return self._resolve_active_profile_id()

    async def get_profile_state(self) -> dict:
        """Frontend RPC: return active profile, selection mode (auto/pinned), and match reason."""
        active_id = self._resolve_active_profile_id()
        active_name = "Global profile"
        if active_id != "default":
            try:
                path = self._game_profile_path(active_id)
                if path.is_file():
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("name"):
                        active_name = str(data["name"]).strip() or active_id
                    else:
                        active_name = f"App {active_id}" if active_id.isdigit() else active_id
            except Exception:
                active_name = active_id

        pinned = str(getattr(self, "_manual_pinned_profile", "") or "").strip()
        return {
            "active_profile": active_id,
            "active_profile_name": active_name,
            "mode": "pinned" if pinned else "auto",
            "pinned_profile": pinned,
            "auto_matched_profile": str(getattr(self, "_auto_matched_profile", "") or ""),
            "auto_match_reason": str(getattr(self, "_auto_match_reason", "") or ""),
            "auto_profile_switching": bool(self.config.get("auto_profile_switching", True)),
        }

    async def set_profile_auto_mode(self) -> str:
        """Clear any manual profile pin and immediately re-apply the auto-detected profile."""
        self._ensure_locks()
        self._manual_pinned_profile = ""
        target_id = "default"
        if self._decky_game_active and self._active_game_app_id:
            matched = self._find_profile_for_steam_app_id(self._active_game_app_id)
            if matched:
                target_id = matched
                self._auto_matched_profile = matched
            else:
                self._auto_matched_profile = ""
                self._auto_match_reason = ""
        elif hasattr(self, "_evaluate_desktop_profile_once"):
            try:
                res = await self._evaluate_desktop_profile_once(apply_now=False)
                if res:
                    target_id = res
            except Exception as e:
                self.host.logger.debug(f"[HyperLED] Desktop auto-profile evaluation failed: {e}")

        msg = await self.apply_game_profile(target_id, manual_override=False)
        await self._emit_status_update(force=True)
        return f"Auto mode enabled ({msg})"

    async def create_named_profile(
        self,
        name: str,
        app_id: str | None = None,
        match: dict | None = None,
        source_profile_id: str | None = None,
    ) -> dict:
        """Create a new named preset or auto-matched profile cloning ``source_profile_id`` or ``default``."""
        clean_name = str(name or "").strip()
        raw_id = str(app_id or "").strip()
        if raw_id:
            if not APP_ID_SAFE_RE.match(raw_id) or raw_id == "default":
                raise Exception("Invalid profile ID")
            profile_id = raw_id
        else:
            if not clean_name:
                raise Exception("Profile name is required")
            profile_id = self._slugify_profile_id(clean_name)

        if not clean_name:
            clean_name = f"App {profile_id}" if profile_id.isdigit() else profile_id

        src_id = str(source_profile_id or "default").strip() or "default"
        try:
            base = await self.get_game_profile(src_id)
        except Exception:
            base = await self.get_game_profile("default")

        if match is not None:
            clean_match = self._sanitize_profile_match(match, app_id=profile_id)
        elif profile_id.isdigit():
            clean_match = self._effective_profile_match(profile_id, None)
        else:
            clean_match = self._empty_profile_match()

        await self.save_game_profile(
            profile_id,
            clean_name,
            base["color"],
            base["blackborderdetector"],
            None,
            base.get("enabled", True) is not False,
            base.get("smoothing"),
            base.get("backgroundEffect"),
            bool(base.get("hdr", False)) if src_id != "default" else self._is_auto_hdr_enabled(),
            base.get("capture_width"),
            base.get("capture_height"),
            clean_match,
        )
        return {
            "app_id": profile_id,
            "name": clean_name,
            "match": clean_match,
        }

    async def list_game_profiles(self) -> list[dict]:
        profiles = []
        for entry in sorted(self.games_dir.glob("*.json")):
            app_id = entry.stem
            if not APP_ID_SAFE_RE.match(app_id):
                continue
            name = f"App {app_id}" if app_id.isdigit() else app_id
            match_cfg = self._empty_profile_match()
            if app_id == "default":
                name = "Global profile"
            else:
                try:
                    data = json.loads(entry.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        if data.get("name"):
                            name = str(data["name"])
                        match_cfg = self._effective_profile_match(app_id, data.get("match"))
                except Exception:
                    match_cfg = self._effective_profile_match(app_id, None)
            profiles.append(
                {
                    "app_id": app_id,
                    "name": name,
                    "match": match_cfg,
                    "has_rules": self._has_profile_match_rules(match_cfg),
                }
            )
        profiles.sort(
            key=lambda p: (
                0 if p["app_id"] == "default" else 1,
                str(p["name"]).lower(),
                str(p["app_id"]),
            )
        )
        return profiles

    async def get_game_profile(self, app_id: str, fallback_name: str | None = None) -> dict:
        """Load and normalize a profile, cascading through fallbacks when no file exists.

        Resolution order:
        1. ``<games_dir>/<app_id>.json`` if it exists on disk (``exists=True``).
        2. ``default.json`` (Global profile) when loading an unsaved game profile
           (``exists=False``), so new game profiles inherit the user's global tuning.
        3. Live HyperHDR RPC sections, or hardcoded defaults if HyperHDR is offline.

        In all cases where ``default.json`` exists, ``foregroundEffect`` (Startup
        Effect) is projected from the master Global profile.
        """
        await asyncio.to_thread(self._refresh_config_from_disk_if_modified)
        path = self._game_profile_path(app_id)
        default_data = await asyncio.to_thread(self._read_default_profile_raw)
        master_fg = self._extract_master_foreground_effect(default_data)
        cfg_w = int(self.config.get("width", DEFAULT_CONFIG["width"]))
        cfg_h = int(self.config.get("height", DEFAULT_CONFIG["height"]))
        default_w, default_h = self._extract_profile_capture_resolution(
            default_data, cfg_w, cfg_h
        )

        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    color_cfg, smoothing_cfg, bb_cfg, bg_cfg = self._merge_sections(data)
                    fb_w, fb_h = (cfg_w, cfg_h) if path.stem == "default" else (default_w, default_h)
                    cap_w, cap_h = self._extract_profile_capture_resolution(data, fb_w, fb_h)
                    return {
                        "app_id": path.stem,
                        "name": str(data.get("name") or fallback_name or (f"App {path.stem}" if path.stem.isdigit() else path.stem)),
                        "exists": True,
                        "enabled": data.get("enabled", True) is not False,
                        "hdr": (
                            False
                            if path.stem == "default"
                            else bool(data.get("hdr", self._is_auto_hdr_enabled()))
                        ),
                        "capture_width": cap_w,
                        "capture_height": cap_h,
                        "color": color_cfg,
                        "smoothing": smoothing_cfg,
                        "blackborderdetector": bb_cfg,
                        "foregroundEffect": master_fg,
                        "backgroundEffect": bg_cfg,
                        "match": self._effective_profile_match(path.stem, data.get("match")),
                    }
            except Exception as e:
                self.host.logger.error(f"[HyperLED] Failed reading game profile {path}: {e}")
                raise Exception(f"Corrupt game profile JSON: {e}")

        # Fall back to saved default.json if loading a new game profile
        if path.stem != "default" and isinstance(default_data, dict):
            color_cfg, smoothing_cfg, bb_cfg, bg_cfg = self._merge_sections(default_data)
            return {
                "app_id": path.stem,
                "name": fallback_name or (f"App {path.stem}" if path.stem.isdigit() else path.stem),
                "exists": False,
                "enabled": True,
                "hdr": self._is_auto_hdr_enabled(),
                "capture_width": default_w,
                "capture_height": default_h,
                "color": color_cfg,
                "smoothing": smoothing_cfg,
                "blackborderdetector": bb_cfg,
                "foregroundEffect": master_fg,
                "backgroundEffect": bg_cfg,
                "match": self._effective_profile_match(path.stem, None),
            }

        rpc_sections = await asyncio.to_thread(self._read_active_hyperhdr_sections_rpc)
        if rpc_sections is not None:
            color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg, _ = rpc_sections
        else:
            color_cfg, smoothing_cfg, bb_cfg, fg_cfg, bg_cfg = self._default_sections()
        return {
            "app_id": path.stem,
            "name": fallback_name or (f"App {path.stem}" if path.stem.isdigit() else path.stem),
            "exists": False,
            "enabled": True,
            "hdr": False if path.stem == "default" else self._is_auto_hdr_enabled(),
            "capture_width": cfg_w,
            "capture_height": cfg_h,
            "color": color_cfg,
            "smoothing": smoothing_cfg,
            "blackborderdetector": bb_cfg,
            "foregroundEffect": fg_cfg,
            "backgroundEffect": bg_cfg,
            "match": self._effective_profile_match(path.stem, None),
        }

    async def save_game_profile(
        self,
        app_id: str,
        name: str,
        color: dict,
        blackborderdetector: dict,
        foregroundEffect: dict | None = None,
        enabled: bool = True,
        smoothing: dict | None = None,
        backgroundEffect: dict | None = None,
        hdr: bool = False,
        capture_width: int | None = None,
        capture_height: int | None = None,
        match: dict | None = None,
    ) -> str:
        """Validate, sanitize, and atomically persist a Global or custom profile JSON.

        Before saving a custom profile, seeds ``default.json`` if absent so
        reverting later has a baseline to restore. Preserves existing
        per-profile ``capture_width``/``capture_height`` and ``match`` rules
        when omitted by callers, and keeps ``foregroundEffect`` exclusively on
        ``default.json`` under ``_default_profile_lock``.
        """
        path = self._game_profile_path(app_id)
        if not isinstance(color, dict) or not isinstance(blackborderdetector, dict):
            raise Exception("color and blackborderdetector must be JSON objects")
        if smoothing is not None and not isinstance(smoothing, dict):
            raise Exception("smoothing must be a JSON object")
        if backgroundEffect is not None and not isinstance(backgroundEffect, dict):
            raise Exception("backgroundEffect must be a JSON object")
        if match is not None and not isinstance(match, dict):
            raise Exception("match must be a JSON object")

        validated_cap: tuple[int, int] | None = None
        if capture_width is not None or capture_height is not None:
            try:
                cap_w = self._parse_int(capture_width, 1, MAX_WIDTH, "Capture Width")
                cap_h = self._parse_int(capture_height, 1, MAX_HEIGHT, "Capture Height")
                validated_cap = (cap_w, cap_h)
            except (TypeError, ValueError) as e:
                raise Exception(f"Invalid capture resolution: {e}")

        await asyncio.to_thread(self._refresh_config_from_disk_if_modified)
        payload = {
            "app_id": path.stem,
            "name": str(name).strip() or f"App {path.stem}",
            "enabled": bool(enabled),
            "hdr": False if path.stem == "default" else bool(hdr),
            "color": self._sanitize_color_config(color),
            "smoothing": self._sanitize_smoothing_config(smoothing),
            "blackborderdetector": self._sanitize_blackborder_config(blackborderdetector),
            "backgroundEffect": (
                self._sanitize_background_effect(backgroundEffect)
                if isinstance(backgroundEffect, dict)
                else self._default_sections()[4]
            ),
        }
        if validated_cap is not None:
            payload["capture_width"] = validated_cap[0]
            payload["capture_height"] = validated_cap[1]
        if path.stem != "default" and match is not None:
            payload["match"] = self._sanitize_profile_match(match, app_id=path.stem)

        if path.stem != "default":
            await asyncio.to_thread(self._ensure_default_profile_exists)

        # Store startup effect exclusively on the master default profile
        def _write_profile() -> None:
            def _preserve_existing_optional_fields() -> None:
                if not path.is_file():
                    return
                try:
                    existing = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(existing, dict):
                        return
                    if (
                        validated_cap is None
                        and "capture_width" in existing
                        and "capture_height" in existing
                    ):
                        ew = self._parse_int(existing["capture_width"], 1, MAX_WIDTH, "Capture Width")
                        eh = self._parse_int(existing["capture_height"], 1, MAX_HEIGHT, "Capture Height")
                        payload["capture_width"] = ew
                        payload["capture_height"] = eh
                    if (
                        path.stem != "default"
                        and match is None
                        and isinstance(existing.get("match"), dict)
                    ):
                        payload["match"] = self._sanitize_profile_match(
                            existing["match"], app_id=path.stem
                        )
                except Exception:
                    pass

            if path.stem == "default":
                with self._default_profile_lock:
                    _preserve_existing_optional_fields()
                    if isinstance(foregroundEffect, dict):
                        payload["foregroundEffect"] = self._sanitize_foreground_effect(foregroundEffect)
                    else:
                        payload["foregroundEffect"] = self._get_master_foreground_effect()
                    tmp_file = path.with_suffix(".tmp")
                    try:
                        tmp_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                        self._chown_to_user(tmp_file)
                        os.replace(tmp_file, path)
                    except Exception:
                        tmp_file.unlink(missing_ok=True)
                        raise
            else:
                _preserve_existing_optional_fields()
                tmp_file = path.with_suffix(".tmp")
                try:
                    tmp_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                    self._chown_to_user(tmp_file)
                    os.replace(tmp_file, path)
                except Exception:
                    tmp_file.unlink(missing_ok=True)
                    raise

        try:
            await asyncio.to_thread(_write_profile)
            if hasattr(self, "_invalidate_profile_match_cache"):
                self._invalidate_profile_match_cache()
            self.host.logger.debug(f"[HyperLED] Saved game profile {path}")
            return "saved"
        except Exception as e:
            self.host.logger.error(f"[HyperLED] Failed saving game profile {path}: {e}")
            raise Exception(f"Failed saving game profile: {e}")

    async def get_startup_effect(self) -> dict:
        """Return the global startup (foreground) effect configuration."""
        return await asyncio.to_thread(self._get_master_foreground_effect)

    async def save_startup_effect(
        self,
        foregroundEffect: dict,
        prev_foreground_effect: dict | None = None,
    ) -> str:
        """Persist the global startup (foreground) effect via JSON-RPC followed sequentially by DB edit if needed."""
        if not isinstance(foregroundEffect, dict):
            raise Exception("foregroundEffect must be a JSON object")

        clean_fg = self._sanitize_foreground_effect(foregroundEffect)
        await asyncio.to_thread(self._save_master_foreground_effect, clean_fg)
        is_local = self._is_local_host(self.config.get("host", "127.0.0.1"))

        if not await self._can_use_hyperhdr_rpc():
            if is_local:
                await asyncio.to_thread(
                    self._apply_sections_to_hyperhdr_db,
                    None,
                    None,
                    None,
                    None,
                    clean_fg,
                    None,
                )
            return "Saved Startup Effect settings (will apply when HyperHDR starts)"

        active_id = self._active_applied_profile or (
            self._active_game_app_id
            if self._active_game_app_id
            and self._game_profile_path(self._active_game_app_id).is_file()
            else "default"
        )
        active_profile = await self.get_game_profile(active_id)
        led_enabled = active_profile.get("enabled", True) is not False
        effective_prev_fg = (
            prev_foreground_effect
            if prev_foreground_effect is not None
            else self._last_applied_fg
        )

        if not led_enabled and clean_fg["enable"]:
            if is_local:
                await asyncio.to_thread(
                    self._apply_sections_to_hyperhdr_db,
                    None,
                    None,
                    None,
                    None,
                    clean_fg,
                    None,
                )
            return "Saved Startup Effect settings (LEDs are currently off)"

        # 1. JSON-RPC call (authenticated via HYPERLED_RPC_SECRET)
        rpc_res = await asyncio.to_thread(
            self._apply_foreground_effect_rpc,
            clean_fg,
            effective_prev_fg,
        )
        if bool(rpc_res.get("rpc_ok", False)):
            return "Applied Startup Effect settings"
        return "Saved Startup Effect settings (live RPC unavailable)"

    async def delete_game_profile(self, app_id: str) -> str:
        """Delete a profile JSON and revert HyperHDR to ``default`` if it was active."""
        path = self._game_profile_path(app_id)
        try:
            path.unlink(missing_ok=True)
            self.host.logger.debug(f"[HyperLED] Deleted game profile {path}")
        except OSError as e:
            raise Exception(f"Failed deleting game profile: {e}")

        if hasattr(self, "_invalidate_profile_match_cache"):
            self._invalidate_profile_match_cache()

        if getattr(self, "_manual_pinned_profile", "") == path.stem:
            self._manual_pinned_profile = ""

        if path.stem != "default" and (
            self._active_game_app_id == path.stem
            or self._active_applied_profile == path.stem
        ):
            try:
                await self.apply_game_profile("default")
            except Exception as e:
                self.host.logger.warning(
                    f"[HyperLED] Failed restoring Global profile after deleting {path.stem}: {e}"
                )
        await self._emit_status_update()
        return "deleted"

    async def apply_game_profile(
        self,
        app_id: str,
        prev_foreground_effect: dict | None = None,
        trigger_foreground: bool = False,
        manual_override: bool = False,
    ) -> str:
        """Apply a saved Global or per-game profile to HyperHDR and sync the capture bridge.

        Serialized under ``_profile_apply_lock`` so concurrent UI edits and Steam
        game transitions cannot interleave RPC/DB updates or desync
        ``_live_applied_state`` / ``_memory_db_state``.

        Execution flow:
        1. Guard against a background Global profile save overwriting an active
           custom per-game profile.
        2. Pause or resume the capture bridge according to ``enabled``,
           ``always_send_bridge_data``, and ``backgroundEffect.enable`` (a live
           capture feed would otherwise override HyperHDR's lower-priority
           background effect), and reconfigure capture resolution if enabled.
        3. If HyperHDR RPC is unavailable (daemon stopped), pre-stage the profile
           into local SQLite so it activates on next start.
        4. Otherwise, lazily hydrate ``_live_applied_state`` / ``_memory_db_state``
           when ``_current_hyperhdr_state_key()`` changes, compute the granular
           diff, and apply live over authenticated loopback JSON-RPC
           (``_send_hyperhdr_json_rpc``, including ``config/setconfig``).
        """
        self._ensure_locks()
        async with self._profile_apply_lock:
            target_path = self._game_profile_path(app_id)
            clean_id = target_path.stem

            if manual_override:
                self._manual_pinned_profile = clean_id

            # Do not overwrite an active custom per-game profile if a background Global commit fires
            if (
                not manual_override
                and clean_id == "default"
                and self._active_game_app_id
                and self._active_game_app_id != "default"
                and self._active_applied_profile in ("", self._active_game_app_id)
                and self._game_profile_path(self._active_game_app_id).is_file()
            ):
                self.host.logger.debug(
                    f"[HyperLED] Saved Global profile without applying over active custom profile '{self._active_game_app_id}'"
                )
                return "Saved Global profile"

            if clean_id != "default":
                await asyncio.to_thread(self._ensure_default_profile_exists)

            prev_prof_label = self._active_applied_profile or "active"
            raw_profile = await self.get_game_profile(clean_id)
            target = self._normalize_profile_dict(raw_profile)
            self._active_applied_profile = target["app_id"]
            global_profile = (
                self._normalize_profile_dict(await self.get_game_profile("default"))
                if clean_id != "default"
                else target
            )
            master_fg = await asyncio.to_thread(self._get_master_foreground_effect)
            can_rpc = await self._can_use_hyperhdr_rpc()
            is_local = self._is_local_host(self.config.get("host", "127.0.0.1"))

            led_enabled = bool(target["enabled"])
            wants_hdr = self._wants_hdr_tonemapping_for_profile(
                target["app_id"], target["hdr"]
            )
            runtime_hdr = bool(
                wants_hdr
                and self._bridge_hdr_detected
                and self._can_hyperhdr_live_lut_hdr()
            )
            if self._bridge_process_alive():
                desired_bridge_hdr = self._desired_bridge_hdr_mode(wants_hdr=wants_hdr)
                await self._send_bridge_ctl_socket(f"HDR {desired_bridge_hdr}", timeout=2.0)
            background_cfg = target["backgroundEffect"]
            bg_enabled = bool(background_cfg.get("enable"))
            always_send = bool(self.config.get("always_send_bridge_data", False))

            prev_bg_was_enabled = bool(
                isinstance(self._live_applied_state, dict)
                and isinstance(self._live_applied_state.get("backgroundEffect"), dict)
                and self._live_applied_state["backgroundEffect"].get("enable")
            )

            # Pause capture bridge when LEDs are off (unless always_send_bridge_data)
            # or while a background effect is active so capture frames don't override it.
            if not led_enabled and not always_send:
                await self._sync_bridge_for_background_effect(
                    True,
                    target["app_id"],
                    led_enabled=False,
                )
            elif led_enabled:
                await self._sync_bridge_for_background_effect(
                    bg_enabled,
                    target["app_id"],
                    led_enabled=True,
                    force_start_when_disabled=(not bg_enabled and prev_bg_was_enabled),
                )

            if self.config.get("per_profile_capture_resolution", False):
                await self._reconfigure_running_bridge()

            effective_prev_fg = (
                prev_foreground_effect
                if prev_foreground_effect is not None
                else self._last_applied_fg
            )
            fg_needed = bool(
                (trigger_foreground and master_fg.get("enable"))
                or (
                    prev_foreground_effect is not None
                    and master_fg != self._sanitize_foreground_effect(effective_prev_fg)
                    if isinstance(effective_prev_fg, dict)
                    else prev_foreground_effect is not None
                )
            )

            if not can_rpc:
                # Daemon is offline: invalidate runtime caches and pre-stage into SQLite.
                self._reset_hyperhdr_runtime_state()
                self._active_applied_profile = target["app_id"]
                if is_local and led_enabled:
                    await asyncio.to_thread(
                        self._apply_sections_to_hyperhdr_db,
                        target["color"],
                        target["smoothing"],
                        target["blackborderdetector"],
                        background_cfg,
                        master_fg if fg_needed else None,
                        False,
                        False,
                        False,
                    )
                self.host.logger.info(
                    f"[HyperLED] Saved HyperHDR profile {target['app_id']} (daemon stopped)"
                )
                await self._emit_status_update()
                return f"Saved {target['name']} profile (will apply when HyperHDR starts)"

            # Hydrate or refresh cached RPC/DB state whenever HyperHDR restarts or target changes.
            state_key = self._current_hyperhdr_state_key()
            if state_key != self._hyperhdr_state_key or self._live_applied_state is None:
                init_state = await asyncio.to_thread(self._read_active_hyperhdr_state_rpc)
                if init_state is None:
                    self.host.logger.warning(
                        f"[HyperLED] Live JSON-RPC state unavailable while applying {target['app_id']}"
                    )
                    return f"Saved {target['name']} profile (live RPC unavailable)"
                self._live_applied_state, self._memory_db_state = init_state
                self._hyperhdr_state_key = state_key

            # Check differences against Global profile (for per-game transitions) and active HyperHDR state
            if clean_id != "default":
                global_runtime_hdr = bool(
                    self._is_auto_hdr_enabled()
                    and self._bridge_hdr_detected
                    and self._can_hyperhdr_live_lut_hdr()
                )
                vs_global_diff = self._compute_profile_diff(
                    {
                        "enabled": global_profile["enabled"],
                        "hdr": global_runtime_hdr,
                        "color": global_profile["color"],
                        "smoothing": global_profile["smoothing"],
                        "blackborderdetector": global_profile["blackborderdetector"],
                        "backgroundEffect": global_profile["backgroundEffect"],
                        "bg_priority_active": bool(global_profile["backgroundEffect"].get("enable")),
                    },
                    {
                        "boot_hdr_tone_mapping": False,
                        "db_hdr_tone_mapping": False,
                        "sparse_processing": bool(global_profile["color"].get("sparse_processing", False)),
                        "smoothing": global_profile["smoothing"],
                        "blackborderdetector": global_profile["blackborderdetector"],
                    },
                    target,
                    runtime_hdr=runtime_hdr,
                )
                self.host.logger.debug(
                    f"[HyperLED] Global vs '{clean_id}' diff: {vs_global_diff['changed_labels']}"
                )

            diff = self._compute_profile_diff(
                self._live_applied_state,
                self._memory_db_state,
                target,
                runtime_hdr=runtime_hdr,
            )
            state_label = "Off" if not led_enabled else target["name"]

            if not diff["any_changed"] and not fg_needed:
                self._active_applied_profile = target["app_id"]
                self.host.logger.debug(
                    f"[HyperLED] Profile '{target['app_id']}' matches '{prev_prof_label}'; no changes to apply"
                )
                await self._emit_status_update()
                return f"Applied {state_label} settings"

            self.host.logger.debug(
                f"[HyperLED] Applying profile diff ({prev_prof_label} -> {target['app_id']}): "
                f"changed={diff['changed_labels']}"
            )

            prev_live = self._live_applied_state
            rpc_res = await asyncio.to_thread(
                self._send_hyperhdr_json_rpc,
                target["color"] if diff["color_changed"] else None,
                target["blackborderdetector"] if diff["bb_changed"] else None,
                master_fg if fg_needed else None,
                prev_live.get("color") if isinstance(prev_live, dict) else None,
                prev_live.get("blackborderdetector") if isinstance(prev_live, dict) else None,
                led_enabled,
                target["smoothing"] if diff["smoothing_changed"] else None,
                prev_live.get("smoothing") if isinstance(prev_live, dict) else None,
                background_cfg if (diff["bg_live_changed"] or diff["bg_db_changed"]) else None,
                prev_live.get("backgroundEffect") if isinstance(prev_live, dict) else None,
                effective_prev_fg if fg_needed else None,
                runtime_hdr if diff["hdr_changed"] else None,
                prev_live.get("hdr") if isinstance(prev_live, dict) else None,
                diff,
            )
            rpc_ok = bool(rpc_res.get("rpc_ok", False))
            setconfig_applied = bool(rpc_res.get("setconfig_applied", False))

            if setconfig_applied and led_enabled:
                prev_mem_dict = (
                    self._memory_db_state
                    if isinstance(self._memory_db_state, dict)
                    else None
                )
                prev_boot_hdr = (
                    bool(prev_mem_dict.get("boot_hdr_tone_mapping", False))
                    if prev_mem_dict
                    else False
                )
                prev_db_hdr = (
                    bool(prev_mem_dict.get("db_hdr_tone_mapping", False))
                    if prev_mem_dict
                    else False
                )
                prev_mem_sm = prev_mem_dict.get("smoothing") if prev_mem_dict else None
                prev_mem_bb = prev_mem_dict.get("blackborderdetector") if prev_mem_dict else None
                next_mem_sm = (
                    target["smoothing"]
                    if target["smoothing"].get("enable", True) or not isinstance(prev_mem_sm, dict)
                    else {**prev_mem_sm, "enable": False}
                )
                next_mem_bb = (
                    target["blackborderdetector"]
                    if target["blackborderdetector"].get("enable", True) or not isinstance(prev_mem_bb, dict)
                    else {**prev_mem_bb, "enable": False}
                )
                self._memory_db_state = {
                    "boot_hdr_tone_mapping": False if diff["hdr_db_changed"] else prev_boot_hdr,
                    "db_hdr_tone_mapping": False if diff["hdr_db_changed"] else prev_db_hdr,
                    "sparse_processing": bool(target["color"].get("sparse_processing", False)),
                    "smoothing": json.loads(json.dumps(next_mem_sm)),
                    "blackborderdetector": json.loads(json.dumps(next_mem_bb)),
                }

            if rpc_ok:
                self._active_applied_profile = target["app_id"]
                live_target = dict(target, hdr=runtime_hdr)
                self._live_applied_state = self._merge_live_applied_state(
                    self._live_applied_state,
                    live_target,
                    bool(led_enabled and bg_enabled),
                )
                self.host.logger.info(
                    f"[HyperLED] Applied HyperHDR settings for {target['app_id']} "
                    f"(enabled={led_enabled}, hdr={runtime_hdr}, wants_hdr={wants_hdr}, setconfig={setconfig_applied})"
                )
                await self._emit_status_update()
                return f"Applied {state_label} settings"

            self.host.logger.warning(
                f"[HyperLED] Live JSON-RPC update failed for {target['app_id']}"
            )
            await self._emit_status_update()
            return f"Saved {target['name']} profile (live RPC unavailable)"

    async def apply_profile_to_game(
        self,
        source_app_id: str,
        target_app_id: str,
        target_name: str | None = None,
    ) -> str:
        """Load an existing profile, save its settings to target_app_id, and apply if active."""
        source_path = self._game_profile_path(source_app_id)
        if not source_path.is_file():
            raise Exception(f"Source profile '{source_app_id}' not found")

        target_path = self._game_profile_path(target_app_id)
        if source_path.stem == target_path.stem:
            raise Exception("Source and target profile cannot be the same")

        source_profile = await self.get_game_profile(source_path.stem)

        existing_target_name = None
        if target_path.is_file():
            try:
                existing_data = json.loads(target_path.read_text(encoding="utf-8"))
                if isinstance(existing_data, dict) and existing_data.get("name"):
                    existing_target_name = str(existing_data["name"]).strip()
            except Exception:
                pass

        default_target_name = (
            "Global profile"
            if target_path.stem == "default"
            else f"App {target_path.stem}"
        )
        resolved_target_name = (
            str(target_name).strip()
            if target_name and str(target_name).strip()
            else existing_target_name or default_target_name
        )

        copied_hdr = (
            False
            if target_path.stem == "default"
            else (
                self._is_auto_hdr_enabled()
                if source_path.stem == "default"
                else bool(source_profile.get("hdr", self._is_auto_hdr_enabled()))
            )
        )

        await self.save_game_profile(
            target_path.stem,
            resolved_target_name,
            source_profile["color"],
            source_profile["blackborderdetector"],
            None,
            source_profile.get("enabled", True) is not False,
            source_profile.get("smoothing"),
            source_profile.get("backgroundEffect"),
            copied_hdr,
            source_profile.get("capture_width"),
            source_profile.get("capture_height"),
        )

        is_target_active = (
            (
                not self._active_game_app_id
                or not self._game_profile_path(self._active_game_app_id).is_file()
            )
            if target_path.stem == "default"
            else self._active_game_app_id == target_path.stem
        )
        if is_target_active:
            return await self.apply_game_profile(target_path.stem)

        return f"Saved {source_profile['name']} settings to {resolved_target_name}"

    async def on_game_state_changed(self, app_id: str, app_name: str = "") -> str:
        """Handle Steam game launch/exit notifications from the Decky frontend.

        Serialized under ``_game_state_lock`` (always acquired *outside*
        ``_profile_apply_lock`` to maintain a strict lock hierarchy). Transitions:
        - Duplicate ``app_id``: no-op unless the running bridge has not yet been
          reconciled with current args (``_active_bridge_args is None``).
        - Entering a game with a saved profile: apply that game's profile.
        - Entering a game without a custom profile (or exiting to Steam UI with
          ``app_id == ""``): revert to ``default`` if a custom game profile was
          previously applied.
        - Always finishes by calling ``_reconfigure_running_bridge()`` so bridge
          flags dependent on game state (e.g. Steam overlay exclusion or
          per-profile capture resolution) stay in sync.
        """
        self._ensure_locks()
        clean_id = str(app_id or "").strip()
        if clean_id and not APP_ID_SAFE_RE.match(clean_id):
            return "ignored"

        async with self._game_state_lock:
            self._decky_game_active = bool(clean_id)
            if clean_id == self._active_game_app_id:
                if self._active_bridge_args is None and await self.status_pipe():
                    await self._reconfigure_running_bridge()
                return "unchanged"

            self._active_game_app_id = clean_id
            result = "idle"

            matched_profile = (
                self._find_profile_for_steam_app_id(clean_id) if clean_id else None
            )
            if matched_profile:
                self._auto_matched_profile = matched_profile
                label = f"{app_name} ({clean_id})" if app_name else f"App {clean_id}"
                self._auto_match_reason = f"Steam: {label}"
            else:
                self._auto_matched_profile = ""
                self._auto_match_reason = ""

            if getattr(self, "_manual_pinned_profile", ""):
                self.host.logger.debug(
                    f"[HyperLED] Game state changed to '{clean_id}' while profile "
                    f"'{self._manual_pinned_profile}' is manually pinned; keeping pinned profile"
                )
                result = "pinned"
            elif clean_id:
                if matched_profile:
                    self.host.logger.info(
                        f"[HyperLED] Game {clean_id} ({app_name}) started; applying saved profile '{matched_profile}'"
                    )
                    result = await self.apply_game_profile(matched_profile)
                else:
                    self.host.logger.debug(
                        f"[HyperLED] Game {clean_id} ({app_name}) started; no custom profile found"
                    )
                    if self._active_applied_profile and self._active_applied_profile != "default":
                        result = await self.apply_game_profile("default")
                    else:
                        result = "no_profile"
            else:
                self.host.logger.info("[HyperLED] Game exited; switching back to Steam UI")
                if self._active_applied_profile and self._active_applied_profile != "default":
                    result = await self.apply_game_profile("default")

            await self._reconfigure_running_bridge()
            await self._emit_status_update()

            return result

