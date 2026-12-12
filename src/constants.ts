/**
 * Shared defaults, validation bounds, dropdown catalogs, and GamepadUI layout
 * constants used across the QAM panel and Settings modal.
 */
import { CSSProperties } from "react";
import { ChannelAdjustment, DraftState, HyperhdrBackgroundEffectConfig, HyperhdrBlackborderConfig, HyperhdrColorConfig, HyperhdrForegroundEffectConfig, HyperhdrSmoothingConfig, SmoothingInterpolatorType } from "./types";

/** Delay before text/numeric draft edits are auto-committed to the backend. */
export const AUTO_APPLY_DEBOUNCE_MS = 2000;
export const HYPERHDR_AUTORESTART_NOTE =
  "Auto-restart of HyperHDR needed for this setting to be applied";
/** Appends the HyperHDR auto-restart hint to a setting description when applicable. */
export const withAutorestartNote = (base: string, showNote: boolean): string =>
  showNote ? `${base} ${HYPERHDR_AUTORESTART_NOTE}` : base;

export const HYPERHDR_BUILD_OPTIONS = [
  { data: "custom", label: "Integrated (Recommended)" },
  { data: "normal", label: "Standard (Upstream)" },
];

/** Default HyperHDR channel calibration matching upstream HyperHDR defaults. */
export const DEFAULT_CHANNEL: ChannelAdjustment = {
  classic_config: false,
  temperatureSetting: "warm",
  temperatureRed: 1.0,
  temperatureGreen: 1.0,
  temperatureBlue: 1.0,
  red: [255, 0, 0],
  green: [0, 255, 0],
  blue: [0, 0, 255],
  cyan: [0, 255, 255],
  magenta: [255, 0, 255],
  yellow: [255, 255, 0],
  white: [255, 255, 255],
  black: [0, 0, 0],
  scaleOutput: 1.0,
  gamma: 1.5,
  luminanceGain: 1.0,
  saturationGain: 1.0,
  backlightThreshold: 0,
  backlightColored: false,
  powerLimit: 1.0,
};

export const DEFAULT_COLOR_CFG: HyperhdrColorConfig = {
  channelAdjustment: [{ ...DEFAULT_CHANNEL }],
  imageToLedMappingType: "advanced",
  sparse_processing: false,
};

export const DEFAULT_BLACKBORDER_CFG: HyperhdrBlackborderConfig = {
  enable: true,
  threshold: 5,
  unknownFrameCnt: 600,
  borderFrameCnt: 50,
  maxInconsistentCnt: 10,
  blurRemoveCnt: 1,
  mode: "default",
};

export const DEFAULT_SMOOTHING_CFG: HyperhdrSmoothingConfig = {
  enable: true,
  type: "HybridRgbInterpolator",
  time_ms: 150,
  updateFrequency: 50,
  smoothingFactor: 0.0,
  stiffness: 150,
  damping: 26,
  y_limit: 0.03,
  antiFlickeringFilter: true,
  continuousOutput: false,
};

export const DEFAULT_FOREGROUND_EFFECT_CFG: HyperhdrForegroundEffectConfig = {
  enable: true,
  type: "effect",
  effect: "Rainbow swirl fast",
  color: [0, 0, 255],
  duration_ms: 3000,
};

export const DEFAULT_BACKGROUND_EFFECT_CFG: HyperhdrBackgroundEffectConfig = {
  enable: false,
  type: "effect",
  effect: "Warm mood blobs",
  color: [255, 138, 0],
};

/** Built-in HyperHDR effect catalog used as an immediate fallback before live RPC query completes. */
export const ALL_HYPERHDR_EFFECTS = [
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
] as const;

/** Maps legacy or shorthand effect names (lowercased) to HyperHDR's canonical effect names. */
export const EFFECT_NAME_ALIASES: Record<string, string> = {
  "cinema bright": "Cinema brighten lights",
  "cinema dim": "Cinema dim lights",
  sparkle: "Sparks",
  "police lights single": "Police Lights Single",
  "police lights solid": "Police Lights Solid",
};

/** Resolves a raw effect name to its canonical HyperHDR name, or returns `fallback` if empty. */
export function normalizeEffectName(raw: unknown, fallback: string): string {
  const clean = typeof raw === "string" ? raw.trim() : "";
  if (!clean) return fallback;
  return EFFECT_NAME_ALIASES[clean.toLowerCase()] ?? clean;
}

export const MAPPING_OPTIONS = [
  {
    data: "advanced",
    label:
      "Multicolor: precise average color for each LED zone, corrected for image gamma",
  },
  {
    data: "unicolor_mean",
    label: "Unicolor: single average color for all LEDs",
  },
];

export const ALLOWED_TEMPERATURE_VALUES = new Set([
  "disabled",
  "cold",
  "neutral",
  "warm",
  "custom",
]);

export const TEMPERATURE_OPTIONS = [
  { data: "disabled", label: "Disabled" },
  { data: "warm", label: "Warm" },
  { data: "neutral", label: "Neutral" },
  { data: "cold", label: "Cold" },
  { data: "custom", label: "Custom" },
];

export const BLACKBORDER_MODE_OPTIONS = [
  { data: "default", label: "Default (3-line scan)" },
  { data: "classic", label: "Classic" },
  { data: "osd", label: "OSD (On-Screen Display safe)" },
  { data: "letterbox", label: "Letterbox Only" },
];

export const SMOOTHING_TYPE_OPTIONS: {
  data: SmoothingInterpolatorType;
  label: string;
}[] = [
  { data: "HybridRgbInterpolator", label: "Hybrid RGB Interpolator" },
  { data: "HybridInterpolator", label: "Hybrid Interpolator" },
  { data: "RgbInterpolator", label: "RGB Interpolator" },
  { data: "YuvInterpolator", label: "YUV Interpolator" },
  { data: "ExponentialInterpolator", label: "Exponential Interpolator" },
  { data: "Stepper", label: "Stepper" },
];

export const SMOOTHING_TYPES_SET = new Set<string>(
  SMOOTHING_TYPE_OPTIONS.map((o) => o.data)
);

/**
 * Builds the sorted effect selector options by merging built-in and live
 * HyperHDR effects, excluding audio-reactive `music:` effects, and prepending
 * the synthetic `"__solid__"` sentinel for solid-color mode.
 */
export function buildEffectDropdownOptions(extraEffects: string[] = []) {
  const merged = Array.from(
    new Set<string>([...ALL_HYPERHDR_EFFECTS, ...extraEffects])
  )
    .filter((name) => !name.trim().toLowerCase().startsWith("music:"))
    .sort((a, b) => a.localeCompare(b));

  return [
    { data: "__solid__", label: "Solid Color" },
    ...merged.map((name) => ({ data: name, label: name })),
  ];
}


export const FPS_PRESETS = [5, 10, 20, 30, 60] as const;

export const MIN_FPS = 2;
export const MAX_FPS = 240;
export const MAX_WIDTH = 3840;
export const MAX_HEIGHT = 2160;
/** Fallback polling cadence (ms) for QAM status (live changes are pushed via `decky.emit`). */
export const STATUS_POLL_MS = 10000;

export const INITIAL_DRAFT: DraftState = {
  fps: 30,
  customFps: "",
  width: "128",
  height: "72",
  perProfileCaptureResolution: false,
  excludeSteamOverlay: true,
  desktopModeCapture: true,
  hyperhdrBuild: "custom",
  autostartHyperhdr: false,
  autostartBridge: false,
  disableWhenUndocked: false,
  alwaysSendBridgeData: false,
  showHdrOption: false,
  autoHdr: true,
  debugLogging: false,
  autoCheckUpdates: true,
  notifyUpdates: true,
};

export const SEGMENT_TRACK_STYLE: CSSProperties = {
  display: "flex",
  gap: "4px",
  width: "100%",
  padding: "4px",
  borderRadius: "6px",
  backgroundColor: "rgba(0, 0, 0, 0.28)",
  border: "1px solid rgba(255, 255, 255, 0.08)",
  boxSizing: "border-box",
};

/**
 * Spatial-navigation props for Steam's `Focusable` containers inside overlays/popups.
 * Returning `true` consumes directional D-pad/stick events at the boundary so
 * gamepad focus cannot escape behind the overlay.
 */
export const TRAP_FOCUS_NAV_PROPS: Record<string, unknown> = {
  onMoveUp: () => true,
  onMoveDown: () => true,
  onMoveLeft: () => true,
  onMoveRight: () => true,
};


export const POPUP_BACKDROP_STYLE: CSSProperties = {
  position: "absolute",
  inset: 0,
  zIndex: 1100,
  backgroundColor: "rgba(0, 0, 0, 0.72)",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  padding: "16px",
  boxSizing: "border-box",
};

