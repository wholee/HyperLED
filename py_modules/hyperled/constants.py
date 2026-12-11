"""Shared configuration defaults, protocol limits, and schema constants.

Imported across all ``hyperled`` mixins to keep default settings, HyperHDR
schema enums, network/IPC bounds, and log-parsing regular expressions defined
in a single place.
"""

import re


# Default values persisted in ``settings.json`` and merged on load.
DEFAULT_CONFIG = {
    # FlatBuffers frame transport: "socket" (local Unix domain socket) or "tcp".
    "connection_type": "socket",
    "host": "127.0.0.1",
    # HyperHDR FlatBuffers video-ingestion port (TCP mode) and JSON-RPC control port.
    "port": 19400,
    "json_rpc_port": 19444,
    # Default Unix socket path created by HyperHDR's flatbufServer when enabled.
    "socket_path": "/tmp/hyperhdr-domain",
    # Bridge TCP connect and per-send I/O timeouts in milliseconds.
    "tcp_startup_timeout": 2000,
    "tcp_runtime_timeout": 500,
    # Downscaled 16:9 capture dimensions: high enough for ambient LED zones while
    # keeping GPU readback, scaling, and FlatBuffers serialization lightweight.
    "fps": 30,
    "width": 128,
    "height": 72,
    "per_profile_capture_resolution": False,
    # Passes the active Steam appId to Gamescope capture to omit Steam overlays.
    "exclude_steam_overlay": True,
    "desktop_mode_capture": True,
    # KMS monitor selection policy: "auto", "external", "internal", or a connector name (e.g. "DP-1").
    "kms_monitor": "auto",
    # Local Web UI HTTP server bind host and port (default: localhost:8095).
    "web_ui_host": "127.0.0.1",
    "web_ui_port": 8095,
    # Selects which bundled AppImage to launch (see HYPERHDR_APPIMAGE_FILES).
    "hyperhdr_build": "custom",
    "autostart_hyperhdr": False,
    "autostart_bridge": False,
    "disable_when_undocked": False,
    "always_send_bridge_data": False,
    "show_always_send_bridge_data": False,
    "show_hdr_option": False,
    "debug_logging": False,
    "auto_check_updates": True,
    "notify_updates": True,
    "last_update_check": 0.0,
    "available_update_version": "",
    "available_update_url": "",
    "update_boot_count": 0,
}

# Self-updater polling cadence, HTTP timeouts, and safety caps.
DEFAULT_GITHUB_REPO = "wholee/HyperLED"
UPDATE_CHECK_INTERVAL_S = 30 * 24 * 60 * 60  # 30 days between automatic checks
UPDATE_BOOT_REMINDER_INTERVAL = 3  # Re-show pending update toast every N boots
UPDATE_STARTUP_DELAY_S = 8.0
UPDATE_HTTP_TIMEOUT_S = 15.0
UPDATE_DOWNLOAD_TIMEOUT_S = 300.0
UPDATE_MAX_ZIP_BYTES = 256 * 1024 * 1024  # 256 MiB ceiling on release archive downloads

# Background /proc CPU sampling cadence and rolling average window.
CPU_SAMPLE_INTERVAL_S = 1.0
CPU_AVG_WINDOW_S = 30.0

# Config keys that affect hyperled-bridge CLI / RESUME arguments; modifying any
# of these triggers a live bridge reconfigure.
BRIDGE_CONFIG_KEYS = (
    "connection_type",
    "host",
    "port",
    "socket_path",
    "tcp_startup_timeout",
    "tcp_runtime_timeout",
    "fps",
    "width",
    "height",
    "per_profile_capture_resolution",
    "exclude_steam_overlay",
    "desktop_mode_capture",
    "kms_monitor",
)

# Built-in HyperHDR effect names used as a UI fallback when HyperHDR is stopped
# or unreachable over JSON-RPC.
FALLBACK_HYPERHDR_EFFECTS = [
    "Atomic swirl",
    "Blue mood blobs",
    "Breath",
    "Candle",
    "Cinema brighten lights",
    "Cinema dim lights",
    "Cold mood blobs",
    "Double swirl",
    "Full color mood blobs",
    "Green mood blobs",
    "Knight rider",
    "Notify blue",
    "Plasma",
    "Police Lights Single",
    "Police Lights Solid",
    "Rainbow swirl",
    "Rainbow swirl fast",
    "Rainbow waves",
    "Red mood blobs",
    "Sea waves",
    "Sparks",
    "Strobe red",
    "Strobe white",
    "System Shutdown",
    "Warm mood blobs",
    "Waves with Color",
]

# Maps legacy or shorthand lowercase effect names to canonical HyperHDR titles.
EFFECT_NAME_ALIASES = {
    "cinema bright": "Cinema brighten lights",
    "cinema dim": "Cinema dim lights",
    "sparkle": "Sparks",
    "police lights single": "Police Lights Single",
    "police lights solid": "Police Lights Solid",
}

# Canonical schema and defaults for per-game and Master ("default") LED
# profiles. Mirrors HyperHDR's internal JSON/SQLite section structure so
# profiles can be merged directly into HyperHDR's DB or JSON-RPC payloads.
DEFAULT_GAME_HYPERHDR_OPTIONS = {
    "enabled": True,
    "hdr": False,
    "color": {
        "channelAdjustment": [
            {
                "classic_config": False,
                "temperatureSetting": "warm",
                "temperatureRed": 1.0,
                "temperatureGreen": 1.0,
                "temperatureBlue": 1.0,
                "red": [255, 0, 0],
                "green": [0, 255, 0],
                "blue": [0, 0, 255],
                "cyan": [0, 255, 255],
                "magenta": [255, 0, 255],
                "yellow": [255, 255, 0],
                "white": [255, 255, 255],
                "black": [0, 0, 0],
                "scaleOutput": 1.0,
                "gamma": 1.5,
                "luminanceGain": 1.0,
                "saturationGain": 1.0,
                # ~1/255: minimum non-zero ambient backlight floor.
                "backlightThreshold": 0.0,
                "backlightColored": False,
                "powerLimit": 1.0,
            }
        ],
        "imageToLedMappingType": "advanced",
        "sparse_processing": False,
    },
    "smoothing": {
        "enable": True,
        "type": "HybridRgbInterpolator",
        "time_ms": 150,
        "updateFrequency": 50,
        "smoothingFactor": 0.0,
        # Spring-damper parameters used by HyperHDR's hybrid/custom interpolators.
        "stiffness": 150,
        "damping": 26,
        "y_limit": 0.03,
        "antiFlickeringFilter": True,
        "continuousOutput": False,
    },
    "blackborderdetector": {
        "enable": True,
        "threshold": 5,
        "unknownFrameCnt": 600,
        "borderFrameCnt": 50,
        "maxInconsistentCnt": 10,
        "blurRemoveCnt": 1,
        "mode": "default",
    },
    "foregroundEffect": {
        "enable": True,
        "type": "effect",
        "effect": "Rainbow swirl fast",
        "color": [0, 0, 255],
        "duration_ms": 3000,
    },
    "backgroundEffect": {
        "enable": False,
        "type": "effect",
        "effect": "Warm mood blobs",
        "color": [255, 138, 0],
    },
}

# Default HyperHDR server ports (JSON-RPC, WebUI HTTP, WebUI HTTPS).
DEFAULT_JSONSERVER_PORT = 19444
DEFAULT_WEBUI_HTTP_PORT = 8090
DEFAULT_WEBUI_HTTPS_PORT = 8092

# Network interface prefixes excluded when picking a LAN IP to display for the
# HyperHDR WebUI URL (containers, bridges, VPNs, and virtual tunnels).
VIRTUAL_IFACE_PREFIXES = (
    "docker",
    "br-",
    "veth",
    "virbr",
    "lxcbr",
    "podman",
    "cni",
    "flannel",
    "kube",
    "tun",
    "tap",
    "wg",
    "tailscale",
    "zt",
)

# Validation bounds for user-supplied settings and protocol buffers.
MIN_FPS = 2
MAX_FPS = 240
MAX_WIDTH = 3840
MAX_HEIGHT = 2160
MAX_TIMEOUT_MS = 60000
# Linux struct sockaddr_un.sun_path is 108 bytes including the NUL terminator.
MAX_UNIX_SOCK_BYTES = 107
# Slightly above HyperHDR's 60s WebUI token-approval prompt timeout.
TOKEN_REQUEST_TIMEOUT_S = 65.0
# Hard cap on buffered unread bytes per JSON-RPC response to guard against OOM.
MAX_RPC_BUFFER_BYTES = 1_048_576

# Allowed enum values for HyperHDR configuration sanitization and build choice.
ALLOWED_TEMP_SETTINGS = {"disabled", "cold", "neutral", "warm", "custom"}
# Bundled AppImage filenames under bin/: "custom" is the HyperLED-patched build
# (e.g. extra smoothing/HDR features), "normal" is upstream HyperHDR.
HYPERHDR_APPIMAGE_FILES = {
    "custom": "HyperHDR-custom.AppImage",
    "normal": "HyperHDR.AppImage",
}
ALLOWED_HYPERHDR_BUILDS = set(HYPERHDR_APPIMAGE_FILES.keys())
ALLOWED_MAPPING_TYPES = {"advanced", "unicolor_mean"}
ALLOWED_BLACKBORDER_MODES = {"default", "classic", "osd", "letterbox"}
ALLOWED_SMOOTHING_TYPES = {
    "Stepper",
    "YuvInterpolator",
    "RgbInterpolator",
    "HybridInterpolator",
    "HybridRgbInterpolator",
    "ExponentialInterpolator",
}
LOCAL_HOST_ALIASES = {"127.0.0.1", "localhost", "::1"}

# HyperHDR SQLite ``settings`` rows stored globally (hyperhdr_inst IS NULL)
# rather than per LED instance (hyperhdr_inst = 0).
GLOBAL_HYPERHDR_SETTINGS_TYPES = {
    "jsonServer",
    "protoServer",
    "flatbufServer",
    "network",
    "forwarder",
    "webConfig",
    "videoGrabber",
    "systemGrabber",
    "logger",
    "general",
    "soundEffect",
    "videoDetection",
    "mqtt",
    "automaticToneMapping",
    "grabberV4L2",
}

# Compiled patterns for stripping terminal colors, validating profile filenames
# against path traversal, and classifying child-process log severity.
ANSI_ESCAPE_RE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
APP_ID_SAFE_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
HYPERHDR_ERROR_LOG_RE = re.compile(
    r"<(?:ERROR|CRITICAL|FATAL)>|\[(?:ERROR|CRITICAL|FATAL)\]", re.IGNORECASE
)
HYPERHDR_WARN_LOG_RE = re.compile(r"<WARNING>|\[WARNING\]", re.IGNORECASE)
BRIDGE_ERROR_LOG_RE = re.compile(
    r"\b(?:failed|error|timed out|connection closed|unsupported|invalid|cannot|unexpected)\b",
    re.IGNORECASE,
)
# Prevents stats lines like "errors=0" from triggering BRIDGE_ERROR_LOG_RE.
BRIDGE_BENIGN_ERROR_RE = re.compile(r"\b(?:errors?|err)\s*[:=]\s*0\b", re.IGNORECASE)

