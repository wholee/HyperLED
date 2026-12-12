/**
 * Typed Decky RPC bindings to the Python backend (`main.py`) and update toast helpers.
 *
 * Each `callable` export maps 1:1 to a method on the backend `Plugin` class.
 */
import { callable, toaster } from "@decky/api";
import { FaDownload } from "react-icons/fa";
import { ApplyUpdateResult, BackgroundEffectStatus, BridgeStatus, CpuUsageSnapshot, DesktopCaptureInfo, GameProfileData, GameProfileSummary, HardwareInfo, HyperhdrBackgroundEffectConfig, HyperhdrBlackborderConfig, HyperhdrColorConfig, HyperhdrForegroundEffectConfig, HyperhdrSmoothingConfig, HyperhdrWebUiInfo, PluginConfig, UpdateCheckResult, UpdateStatus, UpdateToastPayload } from "./types";

// --- HyperHDR daemon lifecycle ---
export const startHyperhdr = callable<[], string>("start_hyperhdr");
export const stopHyperhdr = callable<[], string>("stop_hyperhdr");
export const statusRunning = callable<[], boolean>("status_running");

// --- Gamescope capture bridge & telemetry ---
export const togglePipe = callable<[], string>("toggle_pipe");
export const pausePipe = callable<[boolean?], string>("pause_pipe");
export const statusPipe = callable<[], boolean>("status_pipe");
export const getBridgeStatus = callable<[], BridgeStatus>("get_bridge_status");
export const getKmsMonitors = callable<[], string[]>("get_kms_monitors");
export const setKmsMonitor = callable<
  [string],
  { ok: boolean; monitor: string; reply: string }
>("set_kms_monitor");
export const setBridgeHdrMode = callable<
  [string],
  { ok: boolean; hdr: boolean; hdr_mode: string; reply: string }
>("set_bridge_hdr_mode");
export const setBridgeVerbose = callable<
  [boolean],
  { ok: boolean; verbose: boolean; reply: string }
>("set_bridge_verbose");
export const getDesktopCaptureInfo = callable<[], DesktopCaptureInfo>(
  "get_desktop_capture_info"
);
export const getHardwareInfo = callable<[], HardwareInfo>("get_hardware_info");

export const getCpuUsage = callable<[], CpuUsageSnapshot>("get_cpu_usage");

export const getHyperhdrWebUiInfo = callable<[], HyperhdrWebUiInfo>(
  "get_hyperhdr_webui_info"
);
export const getWebUiLaunchUrl = callable<
  [string?],
  { url: string; port: number }
>("get_web_ui_launch_url");

// --- Plugin configuration ---
export const getConfig = callable<[], PluginConfig>("get_config");
export const setConfig = callable<[PluginConfig], string>("set_config");

// --- HyperHDR effects ---
export const getAvailableEffects = callable<[], string[]>("get_available_effects");
export const getStartupEffect = callable<[], HyperhdrForegroundEffectConfig>(
  "get_startup_effect"
);
export const saveStartupEffect = callable<
  [HyperhdrForegroundEffectConfig, HyperhdrForegroundEffectConfig?],
  string
>("save_startup_effect");
export const getBackgroundEffectStatus = callable<[], BackgroundEffectStatus>(
  "get_background_effect_status"
);

// --- Per-game profiles & game-state tracking ---
export const listGameProfiles = callable<[], GameProfileSummary[]>("list_game_profiles");
export const getGameProfile = callable<[string, string?], GameProfileData>(
  "get_game_profile"
);
/**
 * Persists a global (`"default"`) or per-game profile.
 * Positional arguments mirror `Plugin.save_game_profile` in `main.py`:
 * `(appId, name, color, blackborder, foregroundEffect?, enabled?, smoothing?, backgroundEffect?, hdr?, captureWidth?, captureHeight?)`.
 */
export const saveGameProfile = callable<
  [
    string,
    string,
    HyperhdrColorConfig,
    HyperhdrBlackborderConfig,
    HyperhdrForegroundEffectConfig?,
    boolean?,
    HyperhdrSmoothingConfig?,
    HyperhdrBackgroundEffectConfig?,
    boolean?,
    number?,
    number?
  ],
  string
>("save_game_profile");
export const deleteGameProfile = callable<[string], string>("delete_game_profile");
export const applyGameProfile = callable<
  [string, HyperhdrForegroundEffectConfig?],
  string
>("apply_game_profile");
export const applyProfileToGame = callable<[string, string, string?], string>(
  "apply_profile_to_game"
);
export const onGameStateChanged = callable<[string, string], string>(
  "on_game_state_changed"
);

// --- Self-updater ---
export const getUpdateStatus = callable<[], UpdateStatus>("get_update_status");
export const checkForUpdates = callable<[boolean?], UpdateCheckResult>(
  "check_for_updates"
);
export const applyUpdate = callable<[], ApplyUpdateResult>("apply_update");
export const restartDecky = callable<[], ApplyUpdateResult>("restart_decky");
export const consumePendingUpdateToast = callable<[], UpdateToastPayload | null>(
  "consume_pending_update_toast"
);


// Deduplicates update toasts within a session in case both the live
// `hyperled_update_available` event and the startup pending-toast check fire
// for the same release.
const shownUpdateToastIds = new Set<string>();

/**
 * Displays a Steam notification toast when a newer HyperLED release is available.
 * Safe to call repeatedly with the same release payload; duplicates are ignored.
 */
export function showUpdateAvailableToast(
  payload: UpdateToastPayload | null | undefined
) {
  if (!payload || !payload.latest_version) return;
  const toastId = payload.toast_id || `ver:${payload.latest_version}`;
  if (shownUpdateToastIds.has(toastId)) return;
  shownUpdateToastIds.add(toastId);

  try {
    toaster.toast({
      title: "HyperLED Update Available",
      body: `v${payload.latest_version} is available (installed: v${payload.current_version}). Open HyperLED Settings to update.`,
      icon: <FaDownload />,
      duration: 8000,
      showToast: true,
    });
  } catch {
    // Ignore toaster errors if Steam UI is not ready
  }
}

/** Formats a Unix timestamp in seconds as an EU-standard `DD/MM/YYYY` date string, or `""` if unset/invalid. */
export function formatLastChecked(timestampSec: number): string {
  if (!Number.isFinite(timestampSec) || timestampSec <= 0) return "";
  try {
    const date = new Date(timestampSec * 1000);
    if (Number.isNaN(date.getTime())) return "";
    const day = String(date.getDate()).padStart(2, "0");
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const year = date.getFullYear();
    return `${day}/${month}/${year}`;
  } catch {
    return "";
  }
}

