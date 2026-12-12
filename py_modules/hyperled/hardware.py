"""Hardware form-factor, DMI, battery, and internal DRM panel detection.

Combines unprivileged Linux ``sysfs`` and ``os-release`` signals to distinguish
handhelds and laptops with built-in displays from plugged-in consoles, desktops,
and mini-PCs (such as the Valve Steam Machine ``Fremont``):

1. **DMI / SMBIOS identity** (``/sys/class/dmi/id/``): world-readable vendor,
   product, board, and chassis-type attributes (Valve ``Jupiter`` = Steam Deck
   LCD, ``Galileo`` = Steam Deck OLED, ``Fremont`` / ``Steam Machine`` = Steam
   Machine).
2. **System battery presence** (``/sys/class/power_supply/``): populated system
   batteries (``BAT*`` / ``CMB*``), excluding peripheral/controller batteries
   (``scope == "Device"``) and unpopulated ACPI slots (``present == "0"``).
3. **Internal DRM panel connectors** (``/sys/class/drm/card*-*``): built-in
   ``eDP-*``, ``DSI-*``, and ``LVDS-*`` panels, ignoring synthetic ``Virtual-*``
   and ``Writeback-*`` outputs as well as unpopulated ``disconnected`` APU eDP
   pins on batteryless mini-PCs and consoles.
"""

import functools
import re
from pathlib import Path


DEFAULT_DMI_ROOT = Path("/sys/class/dmi/id")
DEFAULT_POWER_SUPPLY_ROOT = Path("/sys/class/power_supply")
DEFAULT_DRM_ROOT = Path("/sys/class/drm")

INTERNAL_PANEL_PREFIXES = ("edp-", "dsi-", "lvds-")
SYNTHETIC_CONNECTOR_PREFIXES = ("virtual-", "writeback-")

_PLACEHOLDER_DMI_VALUES = {
    "",
    "default string",
    "invalid",
    "n/a",
    "none",
    "not applicable",
    "not specified",
    "oem",
    "system manufacturer",
    "system product name",
    "to be filled by o.e.m.",
    "undefined",
    "unknown",
}

# DMTF SMBIOS enclosure/chassis types representing portable battery-powered devices:
# 8=Portable, 9=Laptop, 10=Notebook, 11=Hand Held, 14=Sub Notebook,
# 30=Tablet, 31=Convertible, 32=Detachable.
_PORTABLE_CHASSIS_TYPES = {8, 9, 10, 11, 14, 30, 31, 32}

_HANDHELD_MODEL_HINTS = (
    "ayaneo",
    "gpd ",
    "legion go",
    "msi claw",
    "onexplayer",
    "rc71l",
    "rc72l",
    "rog ally",
    "steam deck",
    "zotac zone",
)


def _read_sysfs_text(path: Path) -> str:
    """Read and strip a single sysfs attribute file, returning ``''`` on error."""
    try:
        return path.read_text(encoding="utf-8", errors="replace").replace("\x00", "").strip()
    except OSError:
        return ""


def _clean_dmi_label(value: str) -> str:
    """Return ``value`` if it is a meaningful OEM label, or ``''`` for BIOS placeholders."""
    clean = value.strip()
    if clean.lower() in _PLACEHOLDER_DMI_VALUES:
        return ""
    return clean


def strip_card_prefix(connector_name: str) -> str:
    """Strip an optional ``cardN:`` prefix from a DRM connector identifier."""
    clean = (connector_name or "").strip()
    if ":" in clean:
        prefix, rest = clean.split(":", 1)
        if prefix.lower().startswith("card") and prefix[4:].isdigit() and rest:
            return rest
    return clean


def is_internal_panel_connector(connector_name: str) -> bool:
    """Return True for built-in physical display connectors (``eDP-*``, ``DSI-*``, ``LVDS-*``)."""
    return strip_card_prefix(connector_name).lower().startswith(INTERNAL_PANEL_PREFIXES)


def is_synthetic_drm_connector(connector_name: str) -> bool:
    """Return True for virtual/writeback kernel DRM connectors (``Virtual-*``, ``Writeback-*``)."""
    return strip_card_prefix(connector_name).lower().startswith(SYNTHETIC_CONNECTOR_PREFIXES)


def read_dmi_identity(dmi_root: Path = DEFAULT_DMI_ROOT) -> dict:
    """Read world-readable SMBIOS/DMI vendor, product, board, and chassis attributes."""
    sys_vendor = _read_sysfs_text(dmi_root / "sys_vendor")
    board_vendor = _read_sysfs_text(dmi_root / "board_vendor")
    product_name = _read_sysfs_text(dmi_root / "product_name")
    board_name = _read_sysfs_text(dmi_root / "board_name")
    raw_chassis = _read_sysfs_text(dmi_root / "chassis_type")
    chassis_type = int(raw_chassis) if raw_chassis.isdigit() else None
    return {
        "sys_vendor": sys_vendor,
        "board_vendor": board_vendor,
        "product_name": product_name,
        "board_name": board_name,
        "chassis_type": chassis_type,
    }


def read_os_release(os_release_path: Path | None = None) -> dict:
    """Parse ``ID`` and ``VARIANT_ID`` from ``/etc/os-release`` (or ``/usr/lib/os-release``)."""
    candidates = (
        (os_release_path,)
        if os_release_path is not None
        else (Path("/etc/os-release"), Path("/usr/lib/os-release"))
    )
    os_id = ""
    os_variant_id = ""
    for path in candidates:
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip("\"'").strip().lower()
            if key == "ID":
                os_id = val
            elif key == "VARIANT_ID":
                os_variant_id = val
        break
    return {
        "os_id": os_id,
        "os_variant_id": os_variant_id,
    }


@functools.lru_cache(maxsize=1)
def _cached_default_static_identity() -> tuple[dict, dict]:
    """Cache static DMI and ``os-release`` metadata for the lifetime of the process."""
    return read_dmi_identity(DEFAULT_DMI_ROOT), read_os_release(None)


def detect_system_battery(power_supply_root: Path = DEFAULT_POWER_SUPPLY_ROOT) -> bool:
    """Return True if at least one populated system battery is exposed in ``power_supply``.

    Ignores AC mains/USB-C PD supplies (``type != "Battery"``), wireless gamepads
    and HID peripherals (``scope == "Device"``), and empty ACPI battery bays
    (``present == "0"``).
    """
    if not power_supply_root.exists():
        return False

    try:
        entries = list(power_supply_root.iterdir())
    except OSError:
        return False

    for entry in entries:
        name_upper = entry.name.upper()
        scope = _read_sysfs_text(entry / "scope").lower()
        if scope == "device":
            continue

        ps_type = _read_sysfs_text(entry / "type").lower()
        if ps_type and ps_type != "battery":
            continue

        is_acpi_bat = name_upper.startswith(("BAT", "CMB"))
        is_explicit_sys_bat = ps_type == "battery" and scope == "system"
        if not (is_acpi_bat or is_explicit_sys_bat):
            continue

        present = _read_sysfs_text(entry / "present")
        if present == "0":
            continue

        return True

    return False


def inspect_drm_connectors(drm_root: Path = DEFAULT_DRM_ROOT) -> dict:
    """Classify DRM sysfs connectors into connected/disconnected internal and external lists."""
    if not drm_root.exists():
        return {
            "drm_available": False,
            "connected_internal": [],
            "disconnected_internal": [],
            "connected_external": [],
        }

    connected_internal: list[str] = []
    disconnected_internal: list[str] = []
    connected_external: list[str] = []

    try:
        for entry in sorted(drm_root.iterdir(), key=lambda p: p.name):
            name = entry.name
            if "-" not in name or not name.startswith("card"):
                continue
            card_name, connector = name.split("-", 1)
            if not card_name[4:].isdigit() or not connector:
                continue
            if is_synthetic_drm_connector(connector):
                continue

            status_file = entry / "status"
            if not status_file.is_file():
                continue
            status = _read_sysfs_text(status_file).lower()
            if not status:
                continue

            if is_internal_panel_connector(connector):
                # Fixed DSI/LVDS panels without an HPD line may report "unknown"
                # while still active; unpopulated APU eDP pins report "disconnected".
                is_panel_present = status == "connected" or (
                    status == "unknown" and connector.lower().startswith(("dsi-", "lvds-"))
                )
                target = connected_internal if is_panel_present else disconnected_internal
                if connector not in target:
                    target.append(connector)
            elif status == "connected":
                if connector not in connected_external:
                    connected_external.append(connector)
    except OSError:
        return {
            "drm_available": False,
            "connected_internal": [],
            "disconnected_internal": [],
            "connected_external": [],
        }

    return {
        "drm_available": True,
        "connected_internal": connected_internal,
        "disconnected_internal": disconnected_internal,
        "connected_external": connected_external,
    }


def _extract_edid_monitor_name(edid_bytes: bytes) -> str:
    """Extract the ASCII Monitor Name (descriptor tag ``0xFC``) from a 128+ byte EDID blob."""
    if len(edid_bytes) < 128:
        return ""
    for offset in (54, 72, 90, 108):
        block = edid_bytes[offset : offset + 18]
        if len(block) == 18 and block[0:3] == b"\x00\x00\x00" and block[3] == 0xFC:
            raw_text = block[5:18].decode("ascii", errors="ignore").split("\n", 1)[0]
            cleaned = "".join(ch for ch in raw_text if 32 <= ord(ch) <= 126).strip()
            if cleaned:
                return cleaned
    return ""


def read_drm_connector_display_names(drm_root: Path = DEFAULT_DRM_ROOT) -> dict[str, str]:
    """Return human-readable display names keyed by DRM connector (``DP-1`` and ``cardN:DP-1``)."""
    if not drm_root.exists():
        return {}

    names: dict[str, str] = {}
    connector_counts: dict[str, int] = {}
    entries: list[tuple[str, str, str]] = []
    try:
        for entry in sorted(drm_root.iterdir(), key=lambda p: p.name):
            name = entry.name
            if "-" not in name or not name.startswith("card"):
                continue
            card_name, connector = name.split("-", 1)
            if not card_name[4:].isdigit() or not connector:
                continue
            if is_synthetic_drm_connector(connector):
                continue
            status_file = entry / "status"
            if not status_file.is_file():
                continue
            status = _read_sysfs_text(status_file).lower()
            if status != "connected" and not (
                status == "unknown" and connector.lower().startswith(("dsi-", "lvds-"))
            ):
                continue

            edid_name = ""
            edid_file = entry / "edid"
            if edid_file.is_file():
                try:
                    edid_name = _extract_edid_monitor_name(edid_file.read_bytes())
                except OSError:
                    edid_name = ""
            if not edid_name and is_internal_panel_connector(connector):
                edid_name = "Internal Panel"

            entries.append((card_name, connector, edid_name))
            connector_counts[connector] = connector_counts.get(connector, 0) + 1
    except OSError:
        return {}

    for card_name, connector, disp_name in entries:
        if not disp_name:
            continue
        names[f"{card_name}:{connector}"] = disp_name
        if connector_counts.get(connector, 0) == 1:
            names[connector] = disp_name
    return names


def identify_valve_device(
    sys_vendor: str,
    board_vendor: str,
    product_name: str,
    board_name: str,
    os_id: str = "",
) -> tuple[str, str]:
    """Identify known Valve hardware from DMI vendor and product/board codenames.

    Returns ``(device_id, device_name)`` where ``device_id`` is one of
    ``"steam_deck_lcd"``, ``"steam_deck_oled"``, ``"steam_machine"``, or
    ``"generic"``. Requiring a Valve vendor match (or blank OEM fields on
    SteamOS) prevents collisions with unrelated boards sharing codenames like
    ``Galileo`` or ``Jupiter``.
    """
    clean_sys_vendor = _clean_dmi_label(sys_vendor)
    clean_board_vendor = _clean_dmi_label(board_vendor)
    vendor_lower = f"{clean_sys_vendor} {clean_board_vendor}".lower()
    is_valve_vendor = "valve" in vendor_lower or (
        not clean_sys_vendor and not clean_board_vendor and os_id == "steamos"
    )

    tokens = [
        _clean_dmi_label(product_name).lower(),
        _clean_dmi_label(board_name).lower(),
    ]

    for tok in tokens:
        if not tok:
            continue
        if "steam machine" in tok:
            return "steam_machine", "Steam Machine"
        if "steam deck" in tok:
            if "oled" in tok or "galileo" in tok:
                return "steam_deck_oled", "Steam Deck (OLED)"
            return "steam_deck_lcd", "Steam Deck (LCD)"

    if is_valve_vendor:
        for tok in tokens:
            if not tok:
                continue
            if re.match(r"^jupiter(?:\b|[-_ ])", tok):
                return "steam_deck_lcd", "Steam Deck (LCD)"
            if re.match(r"^galileo(?:\b|[-_ ])", tok):
                return "steam_deck_oled", "Steam Deck (OLED)"
            if re.match(r"^fremont(?:\b|[-_ ])", tok):
                return "steam_machine", "Steam Machine"

    return "generic", ""


def _build_generic_device_name(
    sys_vendor: str,
    board_vendor: str,
    product_name: str,
    board_name: str,
) -> str:
    """Format a readable ``'<vendor> <model>'`` label from non-placeholder DMI fields."""
    vendor = _clean_dmi_label(sys_vendor) or _clean_dmi_label(board_vendor)
    model = _clean_dmi_label(product_name) or _clean_dmi_label(board_name)
    if vendor and model:
        if model.lower().startswith(vendor.lower()):
            return model
        return f"{vendor} {model}"
    return model or vendor or "Generic Linux PC"


def detect_hardware_info(
    *,
    dmi_root: Path = DEFAULT_DMI_ROOT,
    power_supply_root: Path = DEFAULT_POWER_SUPPLY_ROOT,
    drm_root: Path = DEFAULT_DRM_ROOT,
    os_release_path: Path | None = None,
) -> dict:
    """Detect device model, form factor, system battery, and internal panel presence."""
    if dmi_root == DEFAULT_DMI_ROOT and os_release_path is None:
        dmi, os_rel = _cached_default_static_identity()
    else:
        dmi = read_dmi_identity(dmi_root)
        os_rel = read_os_release(os_release_path)

    has_battery = detect_system_battery(power_supply_root)
    drm_info = inspect_drm_connectors(drm_root)

    device_id, valve_name = identify_valve_device(
        dmi["sys_vendor"],
        dmi["board_vendor"],
        dmi["product_name"],
        dmi["board_name"],
        os_rel["os_id"],
    )
    device_name = valve_name or _build_generic_device_name(
        dmi["sys_vendor"],
        dmi["board_vendor"],
        dmi["product_name"],
        dmi["board_name"],
    )

    connected_internal = drm_info["connected_internal"]
    disconnected_internal = drm_info["disconnected_internal"]

    if connected_internal:
        has_internal_panel = True
    elif device_id == "steam_machine":
        has_internal_panel = False
    elif device_id in ("steam_deck_lcd", "steam_deck_oled"):
        has_internal_panel = True
    elif disconnected_internal and has_battery:
        # Clamshell laptop or handheld whose built-in panel HPD drops while closed/asleep.
        has_internal_panel = True
    elif not drm_info["drm_available"]:
        has_internal_panel = has_battery
    else:
        # No connected internal panel and no system battery: either only external
        # HDMI/DP connectors exist, or a desktop APU exposes an unpopulated eDP pin.
        has_internal_panel = False

    internal_connectors = (
        list(connected_internal)
        if connected_internal
        else (list(disconnected_internal) if has_internal_panel else [])
    )

    chassis_type = dmi["chassis_type"]
    combined_model_lower = f"{dmi['product_name']} {dmi['board_name']}".lower()
    is_handheld_hint = (
        chassis_type == 11
        or os_rel["os_variant_id"] in ("steamdeck", "handheld", "deck")
        or any(hint in combined_model_lower for hint in _HANDHELD_MODEL_HINTS)
        or (has_battery and any(c.lower().startswith("dsi-") for c in internal_connectors))
    )

    if device_id in ("steam_deck_lcd", "steam_deck_oled"):
        form_factor = "handheld"
    elif device_id == "steam_machine" and not has_internal_panel:
        form_factor = "console"
    elif has_internal_panel:
        if is_handheld_hint:
            form_factor = "handheld"
        elif has_battery or chassis_type in _PORTABLE_CHASSIS_TYPES:
            form_factor = "laptop"
        else:
            form_factor = "desktop"
    else:
        form_factor = "desktop"

    return {
        "device_id": device_id,
        "device_name": device_name,
        "form_factor": form_factor,
        "has_internal_panel": bool(has_internal_panel),
        "has_battery": bool(has_battery),
        "drm_available": bool(drm_info["drm_available"]),
        "internal_connectors": internal_connectors,
        "external_connected": bool(drm_info["connected_external"]),
        "sys_vendor": dmi["sys_vendor"],
        "board_vendor": dmi["board_vendor"],
        "product_name": dmi["product_name"],
        "board_name": dmi["board_name"],
        "chassis_type": chassis_type,
        "os_id": os_rel["os_id"],
        "os_variant_id": os_rel["os_variant_id"],
    }
