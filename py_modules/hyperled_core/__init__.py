"""Shared Python core engine for HyperLED (LED layout, headless hardware RPC, and Web UI auth)."""

from .led_hardware import (
    ALLOWED_COLOR_ORDERS,
    NATIVE_HYPERHDR_IDENTIFY_DRIVERS,
    POPULAR_LED_CONTROLLERS,
    WIZARD_PRIORITY,
    blink_ddp_or_udpraw_direct,
    blink_wled_direct,
    build_led_blink_index_payload,
    build_led_direction_chase_sequence,
    build_led_direction_test_payload,
    build_rgb_wizard_color_payload,
    extract_driver_schemas,
    normalize_color_order,
    normalize_discovered_devices,
    resolve_rgb_byte_order,
)
from .led_layout import (
    ALLOWED_DIRECTIONS,
    ALLOWED_START_POSITIONS,
    DEFAULT_LAYOUT_PARAMS,
    generate_led_layout,
    normalize_layout_params,
    sanitize_hyperhdr_leds_array,
)
from .web_auth import (
    SESSION_COOKIE_NAME,
    WebAuthManager,
    validate_http_host_and_origin,
)

__version__ = "2.1.1"

__all__ = [
    "ALLOWED_COLOR_ORDERS",
    "ALLOWED_DIRECTIONS",
    "ALLOWED_START_POSITIONS",
    "DEFAULT_LAYOUT_PARAMS",
    "NATIVE_HYPERHDR_IDENTIFY_DRIVERS",
    "POPULAR_LED_CONTROLLERS",
    "SESSION_COOKIE_NAME",
    "WIZARD_PRIORITY",
    "WebAuthManager",
    "__version__",
    "blink_ddp_or_udpraw_direct",
    "blink_wled_direct",
    "build_led_blink_index_payload",
    "build_led_direction_chase_sequence",
    "build_led_direction_test_payload",
    "build_rgb_wizard_color_payload",
    "extract_driver_schemas",
    "generate_led_layout",
    "normalize_color_order",
    "normalize_discovered_devices",
    "normalize_layout_params",
    "resolve_rgb_byte_order",
    "sanitize_hyperhdr_leds_array",
    "validate_http_host_and_origin",
]
