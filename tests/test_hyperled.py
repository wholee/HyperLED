"""Unit tests for HyperLED pure-Python logic, lockfile fetcher, and vendored hyperled_core."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_MODULES = REPO_ROOT / "py_modules"
if str(PY_MODULES) not in sys.path:
    sys.path.insert(0, str(PY_MODULES))

import hyperled_core  # noqa: E402
from hyperled.config import ConfigDockMixin  # noqa: E402
from hyperled.constants import DEFAULT_CONFIG  # noqa: E402
from hyperled.controller import HyperledController, build_standalone_arg_parser  # noqa: E402
from hyperled.profiles import ProfilesMixin  # noqa: E402
from hyperled.runtime import RuntimeHost  # noqa: E402
from hyperled.updater import UpdaterMixin  # noqa: E402


def _load_fetch_artifacts_module():
    spec = importlib.util.spec_from_file_location(
        "fetch_artifacts", REPO_ROOT / "scripts" / "fetch_artifacts.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LockfileAndVersionTests(unittest.TestCase):
    def test_vendored_core_version_matches_lockfile(self) -> None:
        lock = json.loads((REPO_ROOT / "artifacts.lock.json").read_text(encoding="utf-8"))
        locked_core = str(lock["core"]["version"]).lstrip("vV")
        self.assertEqual(hyperled_core.__version__, locked_core)

    def test_fetch_artifacts_download_plan_x86_64_and_aarch64(self) -> None:
        mod = _load_fetch_artifacts_module()
        lock = json.loads((REPO_ROOT / "artifacts.lock.json").read_text(encoding="utf-8"))

        for arch in ("x86_64", "aarch64"):
            for variant in ("full", "kms"):
                plan = mod.build_download_plan(
                    lock,
                    out_dir=Path("/tmp/hyperled-test-out"),
                    arch=arch,
                    bridge_variant=variant,
                    appimage_name="HyperHDR-custom.AppImage",
                )
                names = [dest.name for _url, _sha, dest, _mode in plan]
                self.assertIn("HyperHDR-custom.AppImage", names)
                self.assertIn("LICENSE-HyperHDR", names)
                self.assertIn("3RD_PARTY_LICENSES-HyperHDR", names)
                self.assertIn("hyperled-bridge", names)
                for _url, sha, _dest, _mode in plan:
                    self.assertEqual(len(sha), 64)

        core_plan = mod.build_core_download_plan(lock, Path("/tmp/hyperled-test-cache"))
        self.assertIn("python", core_plan)
        self.assertIn("ui", core_plan)
        for _url, sha, _dest in core_plan.values():
            self.assertEqual(len(sha), 64)


class HyperledCoreTests(unittest.TestCase):
    def test_led_layout_generation_and_sanitization(self) -> None:
        res = hyperled_core.generate_led_layout(
            {
                "top": 20,
                "bottom": 18,
                "left": 10,
                "right": 10,
                "direction": "cw",
                "start_position": "bottom-left",
            }
        )
        self.assertEqual(res["total_leds"], 58)
        self.assertEqual(len(res["leds"]), 58)
        sanitized = hyperled_core.sanitize_hyperhdr_leds_array(res["leds"])
        self.assertEqual(len(sanitized), 58)

    def test_rgb_byte_order_solver(self) -> None:
        self.assertEqual(hyperled_core.resolve_rgb_byte_order("r", "g"), "rgb")
        self.assertEqual(hyperled_core.resolve_rgb_byte_order("g", "r"), "grb")
        self.assertEqual(hyperled_core.resolve_rgb_byte_order("b", "g"), "bgr")

    def test_web_auth_ticket_single_use_and_csrf_guard(self) -> None:
        auth = hyperled_core.WebAuthManager(require_auth_on_loopback=True)
        ticket = auth.mint_ticket()
        sid = auth.redeem_ticket(ticket)
        self.assertIsNotNone(sid)
        self.assertIsNone(auth.redeem_ticket(ticket))
        self.assertTrue(
            auth.is_request_authorized({"cookie": f"{hyperled_core.SESSION_COOKIE_NAME}={sid}"})
        )
        self.assertTrue(
            hyperled_core.validate_http_host_and_origin(
                {"host": "127.0.0.1:8095", "origin": "http://127.0.0.1:8095"},
                allowed_port=8095,
            )[0]
        )
        self.assertFalse(
            hyperled_core.validate_http_host_and_origin(
                {"host": "127.0.0.1:8095", "origin": "https://evil.example"},
                allowed_port=8095,
            )[0]
        )


class ProfilesAndConfigTests(unittest.TestCase):
    def test_profile_color_and_smoothing_sanitization(self) -> None:
        color = ProfilesMixin._sanitize_color_config(
            {
                "channelAdjustment": [
                    {"gamma": 0.01, "saturationGain": -5.0, "luminanceGain": 99.0}
                ]
            }
        )
        ch0 = color["channelAdjustment"][0]
        self.assertGreaterEqual(ch0["gamma"], 0.1)
        self.assertGreaterEqual(ch0["saturationGain"], 0.0)
        self.assertLessEqual(ch0["luminanceGain"], 10.0)

        smoothing = ProfilesMixin._sanitize_smoothing_config(
            {"enable": True, "time_ms": 999999, "updateFrequency": 500}
        )
        self.assertTrue(smoothing["enable"])
        self.assertEqual(smoothing["time_ms"], 5000)

    def test_profile_match_sanitization(self) -> None:
        match = ProfilesMixin._sanitize_profile_match(
            {
                "steam_app_ids": ["1245620", "../evil", "1245620"],
                "executables": ["Cyberpunk2077.exe", ""],
            },
            app_id="custom_cp77",
        )
        self.assertEqual(match["steam_app_ids"], ["1245620"])
        self.assertEqual(match["executables"], ["cyberpunk2077.exe"])

    def test_config_validate_clamps_and_accepts_defaults(self) -> None:
        class _DummyConfig(ConfigDockMixin):
            def __init__(self):
                self.config = dict(DEFAULT_CONFIG)

        dummy = _DummyConfig()
        validated = dummy._validate_config(dict(DEFAULT_CONFIG))
        self.assertEqual(validated["fps"], DEFAULT_CONFIG["fps"])
        self.assertEqual(validated["web_ui_port"], DEFAULT_CONFIG["web_ui_port"])
        with self.assertRaises(ValueError):
            ConfigDockMixin._parse_int(999, 1, 120, "fps")

    def test_updater_version_comparison(self) -> None:
        self.assertTrue(UpdaterMixin._is_newer_version("2.2.2", "2.2.1"))
        self.assertTrue(UpdaterMixin._is_newer_version("2.2.0", "2.2.0-beta.1"))
        self.assertFalse(UpdaterMixin._is_newer_version("2.2.2", "2.2.2"))
        self.assertFalse(UpdaterMixin._is_newer_version("2.1.4", "2.2.2"))


class RuntimeHostTests(unittest.TestCase):
    def test_zero_decky_imports_needed_and_cli_flags(self) -> None:
        self.assertNotIn("decky", sys.modules)
        parser = build_standalone_arg_parser()
        args = parser.parse_args(
            ["--standalone", "--config-dir", "/tmp/cfg", "--runtime-dir", "/tmp/run", "--plugin-dir", "/tmp/plug"]
        )
        self.assertTrue(args.standalone)
        self.assertEqual(args.config_dir, Path("/tmp/cfg"))
        self.assertEqual(args.runtime_dir, Path("/tmp/run"))
        self.assertEqual(args.plugin_dir, Path("/tmp/plug"))

    def test_desktop_mode_omits_no_portal_when_unprivileged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host = RuntimeHost.from_standalone(
                plugin_dir=REPO_ROOT,
                settings_dir=root / "cfg",
                runtime_dir=root / "run",
                user_home=root,
                platform_mode="desktop",
            )
            ctrl = HyperledController(host=host)
            ctrl._is_desktop_capture_supported = lambda: False  # type: ignore[method-assign]
            args = ctrl._build_bridge_cfg_args()
            self.assertNotIn("-N", args)
            self.assertNotIn("-D", args)

            # In Decky mode without KMS cap, -N and -D are both passed.
            ctrl.host.platform_mode = "decky"
            decky_args = ctrl._build_bridge_cfg_args()
            self.assertIn("-N", decky_args)
            self.assertIn("-D", decky_args)

    def test_updater_disabled_outside_decky_mode(self) -> None:
        class _DummyUpdater(HyperledController, UpdaterMixin):
            pass

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host = RuntimeHost.from_standalone(
                plugin_dir=REPO_ROOT,
                settings_dir=root / "cfg",
                runtime_dir=root / "run",
                user_home=root,
                platform_mode="desktop",
            )
            ctrl = _DummyUpdater(host=host)
            res_apply = asyncio.run(ctrl.apply_update())
            res_restart = asyncio.run(ctrl.restart_decky())
            self.assertFalse(res_apply["success"])
            self.assertFalse(res_restart["success"])


if __name__ == "__main__":
    unittest.main()
