/**
 * Sanitization, clamping, defaulting, and validation helpers at the boundary
 * between raw backend/HyperHDR JSON and frontend UI state.
 *
 * Inbound `normalize*` / `mapConfigToDraft` functions defensively coerce partial
 * or legacy payloads into well-typed objects with safe bounds while preserving
 * unknown HyperHDR fields. Outbound `validateDraft` strictly validates user
 * edits before sending `PluginConfig` back to `set_config`.
 */
import { ALLOWED_TEMPERATURE_VALUES, BLACKBORDER_MODE_OPTIONS, DEFAULT_BACKGROUND_EFFECT_CFG, DEFAULT_BLACKBORDER_CFG, DEFAULT_CHANNEL, DEFAULT_COLOR_CFG, DEFAULT_FOREGROUND_EFFECT_CFG, DEFAULT_SMOOTHING_CFG, FPS_PRESETS, INITIAL_DRAFT, MAPPING_OPTIONS, MAX_FPS, MAX_HEIGHT, MAX_WIDTH, MIN_FPS, SMOOTHING_TYPES_SET, normalizeEffectName } from "../constants";
import { ChannelAdjustment, DraftState, HyperhdrBackgroundEffectConfig, HyperhdrBlackborderConfig, HyperhdrColorConfig, HyperhdrForegroundEffectConfig, HyperhdrSmoothingConfig, PluginConfig, RgbTuple, SmoothingInterpolatorType } from "../types";

/** Safely extracts a human-readable message from any thrown value. */
export function getErrorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/**
 * Strictly parses an integer within `[min, max]`, returning `null` for blank
 * strings, floats, NaN, or out-of-range values.
 */
export function parseIntInRange(
  raw: string | number,
  min: number,
  max: number
): number | null {
  if (typeof raw === "string" && raw.trim() === "") {
    return null;
  }
  const value = Number(raw);
  if (!Number.isInteger(value) || value < min || value > max) {
    return null;
  }
  return value;
}

export function isValidCustomFps(raw: string): boolean {
  return parseIntInRange(raw, MIN_FPS, MAX_FPS) !== null;
}

/** Coerces `raw` to a finite number clamped to `[min, max]`, or `fallback` if non-finite. */
export function clampNum(
  raw: unknown,
  min: number,
  max: number,
  fallback: number
): number {
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

/** Like `clampNum`, rounded to the nearest integer. */
export function clampInt(
  raw: unknown,
  min: number,
  max: number,
  fallback: number
): number {
  return Math.round(clampNum(raw, min, max, fallback));
}

/**
 * Normalizes a KMS monitor selection policy (`"auto"`, `"external"`,
 * `"internal"`, or a DRM connector name such as `"DP-1"` / `"card1:DP-1"`).
 */
export function normalizeKmsMonitor(raw: unknown): string {
  const clean = typeof raw === "string" ? raw.trim().slice(0, 64) : "";
  if (!clean || clean.toLowerCase() === "next" || /\s/.test(clean)) {
    return INITIAL_DRAFT.kmsMonitor;
  }
  const lower = clean.toLowerCase();
  if (lower === "auto" || lower === "external" || lower === "internal") {
    return lower;
  }
  return clean;
}

/**
 * Validates editable `DraftState` and converts it into a backend `PluginConfig`
 * payload, returning `{ error }` if FPS or capture resolution is invalid.
 */
export function validateDraft(
  d: DraftState
): { config: PluginConfig } | { error: string } {
  const fpsValue =
    d.fps === "custom"
      ? parseIntInRange(d.customFps, MIN_FPS, MAX_FPS)
      : parseIntInRange(d.fps, MIN_FPS, MAX_FPS);
  if (fpsValue === null) {
    return {
      error: `FPS must be an integer between ${MIN_FPS} and ${MAX_FPS}`,
    };
  }

  const widthValue = parseIntInRange(d.width, 1, MAX_WIDTH);
  const heightValue = parseIntInRange(d.height, 1, MAX_HEIGHT);
  if (widthValue === null || heightValue === null) {
    return {
      error: `Resolution must be between 1×1 and ${MAX_WIDTH}×${MAX_HEIGHT}`,
    };
  }

  return {
    config: {
      fps: fpsValue,
      width: widthValue,
      height: heightValue,
      per_profile_capture_resolution: d.perProfileCaptureResolution,
      exclude_steam_overlay: d.excludeSteamOverlay,
      desktop_mode_capture: d.desktopModeCapture,
      kms_monitor: normalizeKmsMonitor(d.kmsMonitor),
      autostart_hyperhdr: d.autostartHyperhdr,
      autostart_bridge: d.autostartBridge,
      disable_when_undocked: d.disableWhenUndocked,
      always_send_bridge_data: d.alwaysSendBridgeData,
      show_hdr_option: d.showHdrOption,
      auto_hdr: d.autoHdr,
      desktop_tray_icon: d.desktopTrayIcon,
      debug_logging: d.debugLogging,
      auto_check_updates: d.autoCheckUpdates,
      notify_updates: d.notifyUpdates,
    },
  };
}

/**
 * Hydrates a backend `PluginConfig` into UI `DraftState`.
 * Maps non-preset FPS values into the `"custom"` radio + `customFps` input and
 * defaults missing opt-out booleans (`exclude_steam_overlay`,
 * `desktop_mode_capture`, `auto_check_updates`, `notify_updates`) to `true`.
 */
export function mapConfigToDraft(cfg: PluginConfig): DraftState {
  const loadedFps = Number(cfg.fps);
  const isPreset = (FPS_PRESETS as readonly number[]).includes(loadedFps);

  return {
    fps: isPreset ? loadedFps : "custom",
    customFps:
      !isPreset && Number.isInteger(loadedFps) && loadedFps >= MIN_FPS
        ? String(loadedFps)
        : "",
    width: String(cfg.width ?? INITIAL_DRAFT.width),
    height: String(cfg.height ?? INITIAL_DRAFT.height),
    perProfileCaptureResolution: Boolean(cfg.per_profile_capture_resolution),
    excludeSteamOverlay:
      typeof cfg.exclude_steam_overlay === "boolean"
        ? cfg.exclude_steam_overlay
        : true,
    desktopModeCapture:
      typeof cfg.desktop_mode_capture === "boolean"
        ? cfg.desktop_mode_capture
        : true,
    kmsMonitor: normalizeKmsMonitor(cfg.kms_monitor),
    autostartHyperhdr: Boolean(cfg.autostart_hyperhdr),
    autostartBridge: Boolean(cfg.autostart_bridge),
    disableWhenUndocked: Boolean(cfg.disable_when_undocked),
    alwaysSendBridgeData: Boolean(cfg.always_send_bridge_data),
    showHdrOption: Boolean(cfg.show_hdr_option),
    autoHdr: typeof cfg.auto_hdr === "boolean" ? cfg.auto_hdr : true,
    desktopTrayIcon:
      typeof cfg.desktop_tray_icon === "boolean" ? cfg.desktop_tray_icon : true,
    debugLogging: Boolean(cfg.debug_logging),
    autoCheckUpdates:
      typeof cfg.auto_check_updates === "boolean"
        ? cfg.auto_check_updates
        : true,
    notifyUpdates:
      typeof cfg.notify_updates === "boolean" ? cfg.notify_updates : true,
  };
}

/**
 * Normalizes color-temperature preset strings, mapping legacy aliases
 * (`"d65"` -> `"neutral"`, `"cool"` -> `"cold"`) and falling back to default.
 */
export function normalizeTemperatureSetting(raw: unknown): string {
  if (typeof raw !== "string") return DEFAULT_CHANNEL.temperatureSetting;
  const val = raw.trim().toLowerCase();
  if (val === "d65") return "neutral";
  if (val === "cool") return "cold";
  if (ALLOWED_TEMPERATURE_VALUES.has(val)) return val;
  return DEFAULT_CHANNEL.temperatureSetting;
}

/** Coerces an unknown value into a 3-element numeric RGB tuple, using per-channel fallbacks. */
export function normalizeRgbTuple(raw: unknown, fallback: RgbTuple): RgbTuple {
  if (Array.isArray(raw) && raw.length >= 3) {
    return [
      Number.isFinite(Number(raw[0])) ? Number(raw[0]) : fallback[0],
      Number.isFinite(Number(raw[1])) ? Number(raw[1]) : fallback[1],
      Number.isFinite(Number(raw[2])) ? Number(raw[2]) : fallback[2],
    ];
  }
  return [...fallback] as RgbTuple;
}

/**
 * Sanitizes a HyperHDR `color` section: clamps channel-0 calibration parameters,
 * maps legacy `"unicolor"` -> `"unicolor_mean"`, and preserves any extra
 * HyperHDR fields as well as additional `channelAdjustment[1..]` entries.
 */
export function normalizeColorConfig(
  raw?: Partial<HyperhdrColorConfig>
): HyperhdrColorConfig {
  const incomingChannels = Array.isArray(raw?.channelAdjustment)
    ? raw!.channelAdjustment
    : [];
  const first = (incomingChannels[0] ?? {}) as Partial<ChannelAdjustment>;

  // Spread `DEFAULT_CHANNEL` then `first` so unknown HyperHDR channel properties
  // survive round-trips, then overwrite each UI-managed field with clamped values.
  const mergedFirst: ChannelAdjustment = {
    ...DEFAULT_CHANNEL,
    ...first,
    classic_config:
      typeof first.classic_config === "boolean"
        ? first.classic_config
        : DEFAULT_CHANNEL.classic_config,
    temperatureSetting: normalizeTemperatureSetting(first.temperatureSetting),
    temperatureRed: clampNum(
      first.temperatureRed,
      0.0,
      1.0,
      DEFAULT_CHANNEL.temperatureRed
    ),
    temperatureGreen: clampNum(
      first.temperatureGreen,
      0.0,
      1.0,
      DEFAULT_CHANNEL.temperatureGreen
    ),
    temperatureBlue: clampNum(
      first.temperatureBlue,
      0.0,
      1.0,
      DEFAULT_CHANNEL.temperatureBlue
    ),
    red: normalizeRgbTuple(first.red, DEFAULT_CHANNEL.red),
    green: normalizeRgbTuple(first.green, DEFAULT_CHANNEL.green),
    blue: normalizeRgbTuple(first.blue, DEFAULT_CHANNEL.blue),
    cyan: normalizeRgbTuple(first.cyan, DEFAULT_CHANNEL.cyan),
    magenta: normalizeRgbTuple(first.magenta, DEFAULT_CHANNEL.magenta),
    yellow: normalizeRgbTuple(first.yellow, DEFAULT_CHANNEL.yellow),
    white: normalizeRgbTuple(first.white, DEFAULT_CHANNEL.white),
    black: normalizeRgbTuple(first.black, DEFAULT_CHANNEL.black),
    scaleOutput: clampNum(
      first.scaleOutput,
      0.0,
      2.0,
      DEFAULT_CHANNEL.scaleOutput
    ),
    gamma: clampNum(first.gamma, 0.1, 5.0, DEFAULT_CHANNEL.gamma),
    luminanceGain: clampNum(
      first.luminanceGain,
      0.0,
      10.0,
      DEFAULT_CHANNEL.luminanceGain
    ),
    saturationGain: clampNum(
      first.saturationGain,
      0.0,
      10.0,
      DEFAULT_CHANNEL.saturationGain
    ),
    backlightThreshold: clampNum(
      first.backlightThreshold,
      0.0,
      1.0,
      DEFAULT_CHANNEL.backlightThreshold
    ),
    backlightColored:
      typeof first.backlightColored === "boolean"
        ? first.backlightColored
        : DEFAULT_CHANNEL.backlightColored,
    powerLimit: clampNum(first.powerLimit, 0.0, 1.0, DEFAULT_CHANNEL.powerLimit),
  };

  const validMappings = new Set(MAPPING_OPTIONS.map((o) => o.data));
  const rawMapping = String(raw?.imageToLedMappingType ?? "").trim();
  // Normalize older HyperHDR/Hyperion `"unicolor"` shorthand to `"unicolor_mean"`.
  const normalizedMapping =
    rawMapping === "unicolor" ? "unicolor_mean" : rawMapping;
  const mappedType = validMappings.has(normalizedMapping)
    ? normalizedMapping
    : DEFAULT_COLOR_CFG.imageToLedMappingType;

  return {
    ...DEFAULT_COLOR_CFG,
    ...(raw ?? {}),
    imageToLedMappingType: mappedType,
    sparse_processing:
      typeof raw?.sparse_processing === "boolean"
        ? raw.sparse_processing
        : DEFAULT_COLOR_CFG.sparse_processing,
    // Keep any secondary channel adjustments untouched beyond channel 0.
    channelAdjustment: [mergedFirst, ...incomingChannels.slice(1)],
  };
}

/** Sanitizes a HyperHDR `blackborderdetector` section, clamping frame counts and validating `mode`. */
export function normalizeBlackborderConfig(
  raw?: Partial<HyperhdrBlackborderConfig>
): HyperhdrBlackborderConfig {
  const validModes = new Set(BLACKBORDER_MODE_OPTIONS.map((o) => o.data));
  const rawMode = String(raw?.mode ?? "").trim();
  const mode = validModes.has(rawMode) ? rawMode : DEFAULT_BLACKBORDER_CFG.mode;
  return {
    enable:
      typeof raw?.enable === "boolean"
        ? raw.enable
        : DEFAULT_BLACKBORDER_CFG.enable,
    threshold: clampInt(
      raw?.threshold,
      0,
      100,
      DEFAULT_BLACKBORDER_CFG.threshold
    ),
    unknownFrameCnt: clampInt(
      raw?.unknownFrameCnt,
      0,
      3000,
      DEFAULT_BLACKBORDER_CFG.unknownFrameCnt
    ),
    borderFrameCnt: clampInt(
      raw?.borderFrameCnt,
      0,
      300,
      DEFAULT_BLACKBORDER_CFG.borderFrameCnt
    ),
    maxInconsistentCnt: clampInt(
      raw?.maxInconsistentCnt,
      0,
      100,
      DEFAULT_BLACKBORDER_CFG.maxInconsistentCnt
    ),
    blurRemoveCnt: clampInt(
      raw?.blurRemoveCnt,
      0,
      20,
      DEFAULT_BLACKBORDER_CFG.blurRemoveCnt
    ),
    mode,
  };
}

/** Sanitizes a HyperHDR `smoothing` section, validating the interpolator type and numeric ranges. */
export function normalizeSmoothingConfig(
  raw?: Partial<HyperhdrSmoothingConfig>
): HyperhdrSmoothingConfig {
  const rawType = typeof raw?.type === "string" ? raw.type.trim() : "";
  const resolvedType: SmoothingInterpolatorType = SMOOTHING_TYPES_SET.has(
    rawType
  )
    ? (rawType as SmoothingInterpolatorType)
    : DEFAULT_SMOOTHING_CFG.type;

  return {
    enable:
      typeof raw?.enable === "boolean"
        ? raw.enable
        : DEFAULT_SMOOTHING_CFG.enable,
    type: resolvedType,
    time_ms: clampInt(raw?.time_ms, 25, 5000, DEFAULT_SMOOTHING_CFG.time_ms),
    updateFrequency: clampNum(
      raw?.updateFrequency,
      20.0,
      200.0,
      DEFAULT_SMOOTHING_CFG.updateFrequency
    ),
    smoothingFactor: clampNum(
      raw?.smoothingFactor,
      0.0,
      1.0,
      DEFAULT_SMOOTHING_CFG.smoothingFactor
    ),
    stiffness: clampInt(
      raw?.stiffness,
      0,
      1000,
      DEFAULT_SMOOTHING_CFG.stiffness
    ),
    damping: clampInt(raw?.damping, 0, 1000, DEFAULT_SMOOTHING_CFG.damping),
    y_limit: clampNum(raw?.y_limit, 0.0, 1.0, DEFAULT_SMOOTHING_CFG.y_limit),
    antiFlickeringFilter:
      typeof raw?.antiFlickeringFilter === "boolean"
        ? raw.antiFlickeringFilter
        : DEFAULT_SMOOTHING_CFG.antiFlickeringFilter,
    continuousOutput:
      typeof raw?.continuousOutput === "boolean"
        ? raw.continuousOutput
        : DEFAULT_SMOOTHING_CFG.continuousOutput,
  };
}

/** Sanitizes a foreground (startup / profile-switch) effect config, capping duration at 15s. */
export function normalizeForegroundEffectConfig(
  raw?: Partial<HyperhdrForegroundEffectConfig>
): HyperhdrForegroundEffectConfig {
  const rawColor = Array.isArray(raw?.color) ? raw!.color : [];
  const color: [number, number, number] = [
    Number.isFinite(Number(rawColor[0])) ? Number(rawColor[0]) : 0,
    Number.isFinite(Number(rawColor[1])) ? Number(rawColor[1]) : 0,
    Number.isFinite(Number(rawColor[2])) ? Number(rawColor[2]) : 255,
  ];
  const rawDuration = Number(raw?.duration_ms);
  const duration_ms =
    Number.isFinite(rawDuration) && rawDuration > 0
      ? Math.min(15000, Math.round(rawDuration))
      : DEFAULT_FOREGROUND_EFFECT_CFG.duration_ms;
  return {
    ...DEFAULT_FOREGROUND_EFFECT_CFG,
    ...(raw ?? {}),
    type: raw?.type === "color" ? "color" : "effect",
    effect: normalizeEffectName(
      raw?.effect,
      DEFAULT_FOREGROUND_EFFECT_CFG.effect
    ),
    color,
    duration_ms,
  };
}

/** Sanitizes a background effect config, clamping RGB channels to `[0, 255]`. */
export function normalizeBackgroundEffectConfig(
  raw?: Partial<HyperhdrBackgroundEffectConfig>
): HyperhdrBackgroundEffectConfig {
  const rawColor = Array.isArray(raw?.color) ? raw!.color : [];
  const color: [number, number, number] = [
    Number.isFinite(Number(rawColor[0]))
      ? clampInt(rawColor[0], 0, 255, 255)
      : 255,
    Number.isFinite(Number(rawColor[1]))
      ? clampInt(rawColor[1], 0, 255, 138)
      : 138,
    Number.isFinite(Number(rawColor[2]))
      ? clampInt(rawColor[2], 0, 255, 0)
      : 0,
  ];
  return {
    ...DEFAULT_BACKGROUND_EFFECT_CFG,
    ...(raw ?? {}),
    enable:
      typeof raw?.enable === "boolean"
        ? raw.enable
        : DEFAULT_BACKGROUND_EFFECT_CFG.enable,
    type: raw?.type === "color" ? "color" : "effect",
    effect: normalizeEffectName(
      raw?.effect,
      DEFAULT_BACKGROUND_EFFECT_CFG.effect
    ),
    color,
  };
}

