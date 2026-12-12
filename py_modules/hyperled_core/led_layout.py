"""Deterministic 2D LED strip perimeter layout generator for HyperHDR.

Computes normalized ``[0.0 .. 1.0]`` ``hmin``/``hmax``/``vmin``/``vmax`` sampling
rectangles for HyperHDR's ``leds`` configuration array from user-friendly edge
counts, stand gap, wiring start position, front-facing direction (clockwise or
counter-clockwise), corner overlap policy, and sampling depths.
"""

from __future__ import annotations

from typing import Any


ALLOWED_START_POSITIONS = (
    "bottom-left",
    "bottom-center",
    "bottom-right",
    "top-left",
    "top-right",
)

ALLOWED_DIRECTIONS = ("cw", "ccw")

DEFAULT_LAYOUT_PARAMS: dict[str, Any] = {
    "top": 32,
    "bottom": 32,
    "left": 18,
    "right": 18,
    "gap_count": 0,
    "gap_position": "center",
    "start_position": "bottom-left",
    "start_offset": 0,
    "direction": "cw",
    "corner_leds": True,
    "h_depth_pct": 8.0,
    "v_depth_pct": 8.0,
    "edge_gap_pct": 0.0,
}


def _clamp_int(value: Any, low: int, high: int, fallback: int) -> int:
    if isinstance(value, bool):
        return fallback
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, parsed))


def _clamp_float(value: Any, low: float, high: float, fallback: float) -> float:
    if isinstance(value, bool):
        return fallback
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return fallback
    if parsed != parsed:  # NaN
        return fallback
    return max(low, min(high, parsed))


def normalize_layout_params(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and clamp a 2D LED layout parameter dictionary."""
    src = raw if isinstance(raw, dict) else {}
    top = _clamp_int(src.get("top"), 0, 512, DEFAULT_LAYOUT_PARAMS["top"])
    bottom = _clamp_int(src.get("bottom"), 0, 512, DEFAULT_LAYOUT_PARAMS["bottom"])
    left = _clamp_int(src.get("left"), 0, 512, DEFAULT_LAYOUT_PARAMS["left"])
    right = _clamp_int(src.get("right"), 0, 512, DEFAULT_LAYOUT_PARAMS["right"])
    gap_count = _clamp_int(src.get("gap_count"), 0, 512, DEFAULT_LAYOUT_PARAMS["gap_count"])

    raw_gap_pos = src.get("gap_position", "center")
    if isinstance(raw_gap_pos, str) and raw_gap_pos.strip().lower() == "center":
        gap_position: str | int = "center"
    else:
        max_slot = max(0, bottom)
        gap_position = _clamp_int(raw_gap_pos, 0, max_slot, max_slot // 2)

    raw_start = str(src.get("start_position") or "bottom-left").strip().lower()
    start_position = (
        raw_start if raw_start in ALLOWED_START_POSITIONS else DEFAULT_LAYOUT_PARAMS["start_position"]
    )
    start_offset = _clamp_int(src.get("start_offset"), -1024, 1024, 0)

    raw_dir = str(src.get("direction") or "cw").strip().lower()
    direction = raw_dir if raw_dir in ALLOWED_DIRECTIONS else "cw"

    corner_leds = bool(
        src.get("corner_leds", DEFAULT_LAYOUT_PARAMS["corner_leds"])
    )
    h_depth_pct = _clamp_float(src.get("h_depth_pct"), 1.0, 45.0, DEFAULT_LAYOUT_PARAMS["h_depth_pct"])
    v_depth_pct = _clamp_float(src.get("v_depth_pct"), 1.0, 45.0, DEFAULT_LAYOUT_PARAMS["v_depth_pct"])
    edge_gap_pct = _clamp_float(src.get("edge_gap_pct"), 0.0, 20.0, DEFAULT_LAYOUT_PARAMS["edge_gap_pct"])

    return {
        "top": top,
        "bottom": bottom,
        "left": left,
        "right": right,
        "gap_count": gap_count,
        "gap_position": gap_position,
        "start_position": start_position,
        "start_offset": start_offset,
        "direction": direction,
        "corner_leds": corner_leds,
        "h_depth_pct": round(h_depth_pct, 2),
        "v_depth_pct": round(v_depth_pct, 2),
        "edge_gap_pct": round(edge_gap_pct, 2),
    }


def _round_coord(val: float) -> float:
    return round(max(0.0, min(1.0, val)), 4)


def generate_led_layout(raw_params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Generate HyperHDR ``leds`` array and normalized metadata from layout parameters.

    Canonical clockwise ring (front view, facing the screen) starts at the
    bottom-left corner and proceeds:
      1. Left edge (bottom -> top)
      2. Top edge (left -> right)
      3. Right edge (top -> bottom)
      4. Bottom edge (right -> left, skipping ``gap_count`` stand-cutout slots)

    Start corner and ``cw``/``ccw`` direction are then applied by rotating/reversing
    this canonical perimeter ring so ``leds[0]`` corresponds to physical LED #1.
    """
    params = normalize_layout_params(raw_params)
    top = params["top"]
    bottom = params["bottom"]
    left = params["left"]
    right = params["right"]
    gap_count = params["gap_count"] if bottom > 0 else 0

    inset = params["edge_gap_pct"] / 100.0
    span = max(0.02, 1.0 - 2.0 * inset)
    h_depth = min(span * 0.5, (params["h_depth_pct"] / 100.0) * span)
    v_depth = min(span * 0.5, (params["v_depth_pct"] / 100.0) * span)
    corner_leds = params["corner_leds"]

    x_min_outer = inset
    x_max_outer = 1.0 - inset
    y_min_outer = inset
    y_max_outer = 1.0 - inset

    # When corner_leds is False, vertical side segments inset away from active
    # top/bottom horizontal bars so corner rectangles do not overlap.
    side_y_top = y_min_outer if (corner_leds or top == 0) else min(y_max_outer, y_min_outer + v_depth)
    side_y_bot = y_max_outer if (corner_leds or bottom == 0) else max(side_y_top, y_max_outer - v_depth)
    side_v_span = max(0.01, side_y_bot - side_y_top)

    ring: list[dict[str, Any]] = []

    # 1. Left edge: bottom -> top
    if left > 0:
        step = side_v_span / left
        for i in range(left):
            vmax = side_y_bot - i * step
            vmin = side_y_bot - (i + 1) * step
            ring.append(
                {
                    "edge": "left",
                    "hmin": _round_coord(x_min_outer),
                    "hmax": _round_coord(x_min_outer + h_depth),
                    "vmin": _round_coord(vmin),
                    "vmax": _round_coord(vmax),
                }
            )

    idx_top_left = len(ring)

    # 2. Top edge: left -> right
    if top > 0:
        step = span / top
        for i in range(top):
            hmin = x_min_outer + i * step
            hmax = x_min_outer + (i + 1) * step
            ring.append(
                {
                    "edge": "top",
                    "hmin": _round_coord(hmin),
                    "hmax": _round_coord(hmax),
                    "vmin": _round_coord(y_min_outer),
                    "vmax": _round_coord(y_min_outer + v_depth),
                }
            )

    idx_top_right = len(ring)

    # 3. Right edge: top -> bottom
    if right > 0:
        step = side_v_span / right
        for i in range(right):
            vmin = side_y_top + i * step
            vmax = side_y_top + (i + 1) * step
            ring.append(
                {
                    "edge": "right",
                    "hmin": _round_coord(x_max_outer - h_depth),
                    "hmax": _round_coord(x_max_outer),
                    "vmin": _round_coord(vmin),
                    "vmax": _round_coord(vmax),
                }
            )

    idx_bottom_right = len(ring)

    # 4. Bottom edge: right -> left (with optional stand gap)
    idx_bottom_center_after_gap = len(ring)
    if bottom > 0:
        total_slots = bottom + gap_count
        step = span / total_slots
        # gap_left_leds = number of physical bottom LEDs to the LEFT of the gap
        if params["gap_position"] == "center":
            gap_left_leds = bottom // 2
        else:
            gap_left_leds = max(0, min(bottom, int(params["gap_position"])))
        gap_right_leds = bottom - gap_left_leds

        # Traversing right -> left: first `gap_right_leds` slots, then skip `gap_count`,
        # then `gap_left_leds` slots.
        for slot in range(total_slots):
            if gap_right_leds <= slot < gap_right_leds + gap_count:
                continue
            if slot == gap_right_leds + gap_count:
                idx_bottom_center_after_gap = len(ring)
            hmax = x_max_outer - slot * step
            hmin = x_max_outer - (slot + 1) * step
            ring.append(
                {
                    "edge": "bottom",
                    "hmin": _round_coord(hmin),
                    "hmax": _round_coord(hmax),
                    "vmin": _round_coord(y_max_outer - v_depth),
                    "vmax": _round_coord(y_max_outer),
                }
            )
        if gap_count == 0:
            idx_bottom_center_after_gap = idx_bottom_right + (bottom // 2)

    total_leds = len(ring)
    if total_leds == 0:
        return {
            "params": params,
            "total_leds": 0,
            "leds": [],
        }

    # Resolve starting anchor index in the canonical CW ring (0 = bottom-left).
    start_pos = params["start_position"]
    direction = params["direction"]

    if direction == "cw":
        anchor_map = {
            "bottom-left": 0,
            "top-left": idx_top_left % total_leds,
            "top-right": idx_top_right % total_leds,
            "bottom-right": idx_bottom_right % total_leds,
            "bottom-center": idx_bottom_center_after_gap % total_leds,
        }
        start_idx = (anchor_map[start_pos] + params["start_offset"]) % total_leds
        ordered = ring[start_idx:] + ring[:start_idx]
    else:
        # Counter-clockwise traversal reverses step direction from the chosen anchor.
        # Note: in CW indexing, `anchor_idx` is the first LED moving CW *from* that corner,
        # so the first LED moving CCW *from* that same corner is `(anchor_idx - 1) % total_leds`.
        anchor_cw_boundary = {
            "bottom-left": 0,
            "top-left": idx_top_left % total_leds,
            "top-right": idx_top_right % total_leds,
            "bottom-right": idx_bottom_right % total_leds,
            "bottom-center": idx_bottom_center_after_gap % total_leds,
        }[start_pos]
        first_ccw_idx = (anchor_cw_boundary - 1 - params["start_offset"]) % total_leds
        ordered = [ring[(first_ccw_idx - k) % total_leds] for k in range(total_leds)]

    hyperhdr_leds = [
        {
            "hmin": item["hmin"],
            "hmax": item["hmax"],
            "vmin": item["vmin"],
            "vmax": item["vmax"],
        }
        for item in ordered
    ]

    return {
        "params": params,
        "total_leds": len(hyperhdr_leds),
        "leds": hyperhdr_leds,
    }


def sanitize_hyperhdr_leds_array(raw_leds: Any) -> list[dict[str, float]]:
    """Sanitize an existing HyperHDR ``config.leds`` list of ``hmin``/``hmax``/``vmin``/``vmax`` dicts."""
    if not isinstance(raw_leds, list):
        return []
    cleaned: list[dict[str, float]] = []
    for item in raw_leds[:1024]:
        if not isinstance(item, dict):
            continue
        hmin = _round_coord(_clamp_float(item.get("hmin"), 0.0, 1.0, 0.0))
        hmax = _round_coord(_clamp_float(item.get("hmax"), hmin, 1.0, min(1.0, hmin + 0.05)))
        vmin = _round_coord(_clamp_float(item.get("vmin"), 0.0, 1.0, 0.0))
        vmax = _round_coord(_clamp_float(item.get("vmax"), vmin, 1.0, min(1.0, vmin + 0.08)))
        cleaned.append(
            {
                "hmin": hmin,
                "hmax": hmax,
                "vmin": vmin,
                "vmax": vmax,
            }
        )
    return cleaned
