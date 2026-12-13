/**
 * Shared TypeScript domain types for HyperLED frontend state, Decky RPC payloads,
 * and HyperHDR JSON configuration structures.
 *
 * Conventions:
 * - Snake-case interfaces (`PluginConfig`, `GameProfileData`, `UpdateStatus`, etc.)
 *   mirror the Python backend's JSON payloads directly.
 * - HyperHDR config interfaces include an index signature (`[key: string]: unknown`)
 *   so unknown or advanced HyperHDR fields survive read-modify-write round-trips.
 */

export type SettingsTabKey = "master" | "per-game" | "led-hardware" | "settings";

export type DeviceFormFactor = "handheld" | "laptop" | "console" | "desktop";

export interface HardwareInfo {
  device_id: string;
  device_name: string;
  form_factor: DeviceFormFactor;
  has_internal_panel: boolean;
  has_battery: boolean;
  drm_available?: boolean;
  internal_connectors?: string[];
  external_connected?: boolean;
  sys_vendor?: string;
  board_vendor?: string;
  product_name?: string;
  board_name?: string;
  chassis_type?: number | null;
  os_id?: string;
  os_variant_id?: string;
}

export interface DesktopCaptureInfo {
  supported: boolean;
  is_root: boolean;
  has_kms_cap: boolean;
  has_internal_panel?: boolean;
  form_factor?: DeviceFormFactor;
}

export type SmoothingInterpolatorType =
  | "Stepper"
  | "YuvInterpolator"
  | "RgbInterpolator"
  | "HybridInterpolator"
  | "HybridRgbInterpolator"
  | "ExponentialInterpolator";

/** Persisted plugin settings payload exchanged with `get_config` / `set_config`. */
export interface PluginConfig {
  connection_type?: "tcp" | "socket";
  host?: string;
  port?: number;
  json_rpc_port?: number;
  socket_path?: string;
  tcp_startup_timeout?: number;
  tcp_runtime_timeout?: number;
  fps: number;
  width: number;
  height: number;
  per_profile_capture_resolution?: boolean;
  exclude_steam_overlay: boolean;
  desktop_mode_capture?: boolean;
  kms_monitor?: string;
  autostart_hyperhdr: boolean;
  autostart_bridge: boolean;
  disable_when_undocked: boolean;
  always_send_bridge_data: boolean;
  show_hdr_option?: boolean;
  auto_hdr?: boolean;
  desktop_tray_icon?: boolean;
  web_ui_port?: number;
  debug_logging: boolean;
  auto_check_updates: boolean;
  notify_updates: boolean;
}

/**
 * Editable UI form state corresponding to `PluginConfig`.
 * Numeric text fields (`customFps`, `width`, `height`) are stored as strings so
 * users can clear or partially type values before validation in `validateDraft`.
 */
export interface DraftState {
  fps: number | "custom";
  customFps: string;
  width: string;
  height: string;
  perProfileCaptureResolution: boolean;
  excludeSteamOverlay: boolean;
  desktopModeCapture: boolean;
  kmsMonitor: string;
  autostartHyperhdr: boolean;
  autostartBridge: boolean;
  disableWhenUndocked: boolean;
  alwaysSendBridgeData: boolean;
  showHdrOption: boolean;
  autoHdr: boolean;
  desktopTrayIcon: boolean;
  debugLogging: boolean;
  autoCheckUpdates: boolean;
  notifyUpdates: boolean;
}

export interface UpdateStatus {
  current_version: string;
  repo: string;
  auto_check_updates: boolean;
  notify_updates: boolean;
  last_update_check: number;
  available_version: string;
  update_available: boolean;
  download_url: string;
  update_boot_count: number;
}

export interface UpdateCheckResult {
  success: boolean;
  update_available: boolean;
  current_version: string;
  latest_version: string;
  download_url: string;
  release_url: string;
  repo: string;
  error?: string;
  message: string;
}

export interface ApplyUpdateResult {
  success: boolean;
  version?: string;
  restarting: boolean;
  message: string;
}

export interface UpdateToastPayload {
  toast_id?: string;
  latest_version: string;
  current_version: string;
  repo?: string;
}

/** 8-bit `[R, G, B]` color tuple (0-255 per channel). */
export type RgbTuple = [number, number, number];

/** HyperHDR `color.channelAdjustment[]` entry controlling calibration, gamma, and color matrix. */
export interface ChannelAdjustment {
  classic_config: boolean;
  temperatureSetting: string;
  temperatureRed: number;
  temperatureGreen: number;
  temperatureBlue: number;
  red: RgbTuple;
  green: RgbTuple;
  blue: RgbTuple;
  cyan: RgbTuple;
  magenta: RgbTuple;
  yellow: RgbTuple;
  white: RgbTuple;
  black: RgbTuple;
  scaleOutput: number;
  gamma: number;
  luminanceGain: number;
  saturationGain: number;
  backlightThreshold: number;
  backlightColored: boolean;
  powerLimit: number;
  [key: string]: unknown;
}

export interface HyperhdrColorConfig {
  channelAdjustment: ChannelAdjustment[];
  imageToLedMappingType: string;
  sparse_processing: boolean;
  [key: string]: unknown;
}

export interface HyperhdrBlackborderConfig {
  enable: boolean;
  threshold: number;
  unknownFrameCnt: number;
  borderFrameCnt: number;
  maxInconsistentCnt: number;
  blurRemoveCnt: number;
  mode: string;
  [key: string]: unknown;
}

export interface HyperhdrSmoothingConfig {
  enable: boolean;
  type: SmoothingInterpolatorType;
  time_ms: number;
  updateFrequency: number;
  smoothingFactor: number;
  stiffness: number;
  damping: number;
  y_limit: number;
  antiFlickeringFilter: boolean;
  continuousOutput: boolean;
  [key: string]: unknown;
}

export interface HyperhdrForegroundEffectConfig {
  enable: boolean;
  type: "effect" | "color";
  effect: string;
  color: [number, number, number];
  duration_ms: number;
  [key: string]: unknown;
}

export interface HyperhdrBackgroundEffectConfig {
  enable: boolean;
  type: "effect" | "color";
  effect: string;
  color: [number, number, number];
  [key: string]: unknown;
}

/** Full profile payload for either the global (`"default"`) or a per-game profile. */
export interface GameProfileData {
  app_id: string;
  name: string;
  exists?: boolean;
  enabled?: boolean;
  hdr?: boolean;
  capture_width?: number;
  capture_height?: number;
  color: HyperhdrColorConfig;
  blackborderdetector: HyperhdrBlackborderConfig;
  smoothing?: HyperhdrSmoothingConfig;
  foregroundEffect?: HyperhdrForegroundEffectConfig;
  backgroundEffect?: HyperhdrBackgroundEffectConfig;
}

export interface GameProfileSummary {
  app_id: string;
  name: string;
}

/** Reports whether a HyperHDR background effect is currently superseding frame capture. */
export interface BackgroundEffectStatus {
  active: boolean;
  source_name: string;
  is_default: boolean;
}

export type StatusBannerTone = "success" | "info" | "error";

export interface StatusBanner {
  id?: number;
  text: string;
  isError: boolean;
  tone?: StatusBannerTone;
  durationMs?: number;
}


/** Live state of the Gamescope-to-HyperHDR FlatBuffers capture bridge. */
export type BridgeStatus = {
  running: boolean;
  connected: boolean;
  paused: boolean;
  target: string;
  source?: string;
  monitor?: string;
  res?: string;
  fps?: number;
  sent_fps?: number;
  path?: string;
  hdr?: boolean;
  hdr_mode?: string;
  verbose?: boolean;
};

/** Combined live status snapshot pushed by the backend via `decky.emit("hyperled_status_changed")`. */
export interface PluginStatusSnapshot {
  running: boolean;
  bridge: BridgeStatus;
  bg_effect: BackgroundEffectStatus;
}

export interface ProcessCpuStat {
  running: boolean;
  paused: boolean;
  current: number | null;
  avg_30s: number | null;
  window_s: number;
}

export interface CpuUsageSnapshot {
  signal?: "HDR" | "SDR" | null;
  hyperhdr: ProcessCpuStat;
  bridge: ProcessCpuStat;
}

export interface HyperhdrWebUiInfo {
  ip: string;
  ips: string[];
  http_port: number;
  https_port: number;
  controller_type?: string;
  is_debug_file_controller?: boolean;
}

export interface DropdownOptionEntry {
  data: string;
  label: string;
}

/** Request payload to open an in-modal gamepad-friendly dropdown overlay. */
export interface DropdownOverlayRequest {
  title: string;
  options: DropdownOptionEntry[];
  selectedOption: string;
  onSelect: (opt: DropdownOptionEntry) => void;
  triggerEl: HTMLElement | null;
}

export interface ColorMatrixValues {
  red: RgbTuple;
  green: RgbTuple;
  blue: RgbTuple;
  cyan: RgbTuple;
  magenta: RgbTuple;
  yellow: RgbTuple;
  white: RgbTuple;
  black: RgbTuple;
}

/** Request payload to open the RGB color matrix calibration overlay (8-point in ICE mode, 3-channel RGB in classic mode). */
export interface ColorMatrixOverlayRequest {
  initialValues: ColorMatrixValues;
  classicConfig?: boolean;
  onChange: (next: ColorMatrixValues) => void;
  triggerEl: HTMLElement | null;
}

/** Unified shape shared by foreground (startup/switch) and background effect editors. */
export interface EffectValue {
  enable: boolean;
  type: "effect" | "color";
  effect: string;
  color: [number, number, number];
  duration_ms?: number;
}

