/**
 * Root centered settings modal for HyperLED.
 *
 * Intentionally sized to a centered dialog (leaving the screen edges visible)
 * so users can watch live LED lighting changes against their game while tuning
 * color, smoothing, and blackbar parameters.
 *
 * Responsibilities:
 * - Coordinates the three tabs (`Global profile`, `Custom Game Profile`, `Settings`).
 * - Syncs plugin-level feature flags, HyperHDR build mode, and Web UI info.
 * - Polls live HyperHDR & Bridge CPU telemetry every second.
 * - Tracks whether the currently running game has a saved custom profile so the
 *   header badge, tab label, and Global-profile edit lock stay in sync.
 * - Hosts in-modal stacked overlays (`DropdownSelectOverlay`, `ColorMatrixOverlay`,
 *   `AdvancedOptionsOverlay`) via React context with deterministic focus restoration.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Focusable, ModalRoot, Navigation, SideMenu } from "@decky/ui";
import { FaExclamationTriangle, FaGamepad, FaPalette, FaSlidersH } from "react-icons/fa";
import { getConfig, getCpuUsage, getGameProfile, getHyperhdrWebUiInfo, setConfig } from "../api";
import { StatusBannerBadge, setStatusBanner, useStatusBanner } from "./StatusBanner";
import { SegmentButton } from "./common/Controls";
import { ColorMatrixOverlayContext, DropdownOverlayContext } from "./common/OverlayContexts";
import { AdvancedOptionsOverlay, ColorMatrixOverlay, DropdownSelectOverlay } from "./overlays/Overlays";
import { MasterSettingsTabContent } from "./tabs/MasterSettingsTabContent";
import { PerGameTabContent } from "./tabs/PerGameTabContent";
import { SettingsTabContent } from "./tabs/SettingsTabContent";
import { SEGMENT_TRACK_STYLE, TRAP_FOCUS_NAV_PROPS } from "../constants";
import { useRunningAppInfo } from "../hooks/usePluginState";
import { ColorMatrixOverlayRequest, CpuUsageSnapshot, DropdownOverlayRequest, HyperhdrBuild, HyperhdrWebUiInfo, ProcessCpuStat, SettingsTabKey } from "../types";
import { getErrorMessage } from "../utils/normalize";
import { ModalMenuStoreLike, closeAllSideMenus, ensureBottomFocusVisible } from "../utils/steamUi";

// Module-level cache prevents the HyperHDR Web UI URL line in the header from
// flashing blank on subsequent modal opens while the fresh lookup is in flight.
let cachedHyperhdrWebUiInfo: HyperhdrWebUiInfo | null = null;

/** Formats a process CPU percentage for the live telemetry bar (`"--"` when stopped, `"..."` while sampling). */
function formatCpuPct(
  stat: ProcessCpuStat | undefined,
  field: "current" | "avg_30s"
): string {
  if (!stat || !stat.running) return "--";
  const val = stat[field];
  if (typeof val !== "number" || !Number.isFinite(val)) return "...";
  return `${val.toFixed(1)}%`;
}

/**
 * Compact status pill displaying a process's state dot (green = active,
 * amber = paused, gray = stopped) along with current and 30-second average CPU%.
 */
function CpuProcessItem({
  label,
  stat,
}: {
  label: string;
  stat?: ProcessCpuStat;
}) {
  const running = Boolean(stat?.running);
  const paused = Boolean(running && stat?.paused);
  const dotColor = !running
    ? "rgba(255, 255, 255, 0.28)"
    : paused
      ? "#ffb74d"
      : "#66bb6a";
  const valueColor = running ? "#eef3f8" : "rgba(255, 255, 255, 0.42)";

  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: "6px",
        fontSize: "10.5px",
        lineHeight: 1.2,
        whiteSpace: "nowrap",
        fontVariantNumeric: "tabular-nums",
      }}
    >
      <span
        style={{
          width: "6px",
          height: "6px",
          borderRadius: "50%",
          backgroundColor: dotColor,
          flexShrink: 0,
        }}
      />
      <span style={{ fontWeight: 600, color: "#dce3ea" }}>{label}</span>
      <span style={{ color: "rgba(255, 255, 255, 0.52)" }}>
        Current{" "}
        <span style={{ color: valueColor, fontWeight: 600 }}>
          {formatCpuPct(stat, "current")}
        </span>
      </span>
      <span style={{ color: "rgba(255, 255, 255, 0.28)" }}>·</span>
      <span style={{ color: "rgba(255, 255, 255, 0.52)" }}>
        30s avg{" "}
        <span style={{ color: valueColor, fontWeight: 600 }}>
          {formatCpuPct(stat, "avg_30s")}
        </span>
      </span>
    </div>
  );
}

/**
 * Full-featured HyperLED settings dialog rendered via Decky's `showModal`.
 * Notifies the caller of mount/unmount via `onMountedChange` so the QAM tile
 * can avoid spawning duplicate modal instances.
 */
export function HyperledSettingsModal({
  closeModal,
  targetWindow,
  targetMenuStore,
  onMountedChange,
}: {
  closeModal?: () => void;
  targetWindow?: Window;
  targetMenuStore?: ModalMenuStoreLike;
  onMountedChange?: (mounted: boolean) => void;
}) {
  const status = useStatusBanner();
  const runningApp = useRunningAppInfo();
  const [activeTab, setActiveTab] = useState<SettingsTabKey>("master");
  const [cpuUsage, setCpuUsage] = useState<CpuUsageSnapshot | null>(null);
  const [webUiInfo, setWebUiInfo] = useState<HyperhdrWebUiInfo | null>(
    () => cachedHyperhdrWebUiInfo
  );
  const [hasExistingGameProfile, setHasExistingGameProfile] = useState(false);
  const [profileDisplayName, setProfileDisplayName] = useState("");
  const [showHdrOption, setShowHdrOption] = useState(false);
  const [autoHdr, setAutoHdr] = useState(true);
  const [perProfileCaptureResolution, setPerProfileCaptureResolution] =
    useState(false);
  const [showAlwaysSendBridgeData, setShowAlwaysSendBridgeData] =
    useState(false);
  const [hyperhdrBuild, setHyperhdrBuild] = useState<HyperhdrBuild>("custom");
  const [advancedOptionsOpen, setAdvancedOptionsOpen] = useState(false);
  const [dropdownPopup, setDropdownPopup] =
    useState<DropdownOverlayRequest | null>(null);
  const [colorMatrixPopup, setColorMatrixPopup] =
    useState<ColorMatrixOverlayRequest | null>(null);

  const modalHeaderRef = useRef<HTMLDivElement | null>(null);
  const scrollBodyRef = useRef<HTMLDivElement | null>(null);
  const pendingFocusRestoreRef = useRef<(() => HTMLElement | null) | null>(null);
  const settingsTabClickCountRef = useRef(0);
  const settingsTabClickTimerRef = useRef<ReturnType<typeof setTimeout> | null>(
    null
  );
  // Serializes rapid toggles in AdvancedOptionsOverlay so concurrent read-modify-write
  // `setConfig` calls cannot overwrite each other out of order.
  const advancedSaveChainRef = useRef<Promise<void>>(Promise.resolve());
  const onMountedChangeRef = useRef(onMountedChange);
  onMountedChangeRef.current = onMountedChange;

  // Post-mount coordination with SteamOS side menus (QAM):
  // React runs child effects (`ModalRoot`, `Focusable`, `autoFocus`) before
  // this parent effect, so the modal's focus tree is already attached when we
  // close the QAM. Immediately claim focus on the tab bar if closing the side
  // menus moved focus outside the modal.
  useEffect(() => {
    onMountedChangeRef.current?.(true);
    closeAllSideMenus(targetMenuStore);

    const headerEl = modalHeaderRef.current;
    const doc = headerEl?.ownerDocument;
    if (headerEl && doc && !headerEl.parentElement?.contains(doc.activeElement)) {
      headerEl
        .querySelector<HTMLElement>(".hyperled-segment-btn")
        ?.focus?.({ preventScroll: true });
    }

    return () => {
      if (settingsTabClickTimerRef.current !== null) {
        clearTimeout(settingsTabClickTimerRef.current);
        settingsTabClickTimerRef.current = null;
      }
      onMountedChangeRef.current?.(false);
    };
  }, [targetMenuStore]);

  useEffect(() => {
    if (scrollBodyRef.current) {
      scrollBodyRef.current.scrollTop = 0;
    }
  }, [activeTab]);

  // Re-sync hidden-option flags and HyperHDR build mode whenever switching tabs
  // so changes made in Settings or Advanced Options reflect immediately.
  useEffect(() => {
    let cancelled = false;
    void getConfig()
      .then((cfg) => {
        if (!cancelled) {
          setShowHdrOption(Boolean(cfg?.show_hdr_option));
          setAutoHdr(cfg?.auto_hdr !== false);
          setPerProfileCaptureResolution(
            Boolean(cfg?.per_profile_capture_resolution)
          );
          setShowAlwaysSendBridgeData(
            Boolean(cfg?.show_always_send_bridge_data)
          );
          setHyperhdrBuild(
            cfg?.hyperhdr_build === "normal" ? "normal" : "custom"
          );
        }
      })
      .catch(() => {
        // Keep default hidden state on error
      });
    return () => {
      cancelled = true;
    };
  }, [activeTab]);

  useEffect(() => {
    let cancelled = false;
    void getHyperhdrWebUiInfo()
      .then((info) => {
        if (!cancelled && info) {
          cachedHyperhdrWebUiInfo = info;
          setWebUiInfo(info);
        }
      })
      .catch(() => {
        // Keep existing Web UI info on transient lookup error
      });
    return () => {
      cancelled = true;
    };
  }, [activeTab]);

  // Poll HyperHDR and Bridge CPU usage once per second while the modal is open,
  // using `inFlight` to prevent overlapping RPCs if a poll takes >1s.
  useEffect(() => {
    let cancelled = false;
    let inFlight = false;

    const refreshCpuUsage = async () => {
      if (cancelled || inFlight) return;
      inFlight = true;
      try {
        const snapshot = await getCpuUsage();
        if (!cancelled && snapshot) {
          setCpuUsage(snapshot);
        }
      } catch {
        // Ignore transient CPU polling errors
      } finally {
        inFlight = false;
      }
    };

    void refreshCpuUsage();
    const timer = setInterval(() => {
      void refreshCpuUsage();
    }, 1000);

    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  // Check whether the currently running game has a saved custom profile on disk
  // so the header badge, tab label, and Global-profile edit lock stay accurate.
  useEffect(() => {
    let cancelled = false;

    if (!runningApp.appId || runningApp.appId === "default") {
      setHasExistingGameProfile(false);
      setProfileDisplayName("");
      return;
    }

    void getGameProfile(runningApp.appId, runningApp.appName)
      .then((data) => {
        if (cancelled) return;
        setHasExistingGameProfile(Boolean(data.exists));
        setProfileDisplayName(
          data.name || runningApp.appName || `App ${runningApp.appId}`
        );
      })
      .catch(() => {
        if (cancelled) return;
        setHasExistingGameProfile(false);
        setProfileDisplayName("");
      });

    return () => {
      cancelled = true;
    };
  }, [runningApp.appId, runningApp.appName]);

  const handleProfilePresenceChange = useCallback(
    (exists: boolean, resolvedName?: string) => {
      setHasExistingGameProfile(exists);
      if (resolvedName) {
        setProfileDisplayName(resolvedName);
      }
    },
    []
  );

  const hasSubOverlay = Boolean(
    dropdownPopup || colorMatrixPopup || advancedOptionsOpen
  );

  // Restore gamepad focus to the originating control right after React commits
  // the overlay unmount and re-enables the underlying modal surface.
  useEffect(() => {
    if (hasSubOverlay) return;
    const resolveTarget = pendingFocusRestoreRef.current;
    if (!resolveTarget) return;
    pendingFocusRestoreRef.current = null;
    const target = resolveTarget();
    if (target?.isConnected) {
      target.focus({ preventScroll: true });
    }
  }, [hasSubOverlay]);

  const closeDropdownPopup = useCallback(() => {
    const trigger = dropdownPopup?.triggerEl ?? null;
    pendingFocusRestoreRef.current = trigger ? () => trigger : null;
    setDropdownPopup(null);
  }, [dropdownPopup]);

  const closeColorMatrixPopup = useCallback(() => {
    const trigger = colorMatrixPopup?.triggerEl ?? null;
    pendingFocusRestoreRef.current = trigger ? () => trigger : null;
    setColorMatrixPopup(null);
  }, [colorMatrixPopup]);

  const closeAdvancedOptions = useCallback(() => {
    pendingFocusRestoreRef.current = () =>
      modalHeaderRef.current?.querySelector<HTMLElement>(
        '[data-tab="settings"]'
      ) ?? null;
    setAdvancedOptionsOpen(false);
  }, []);

  const resetSettingsTabClicks = useCallback(() => {
    settingsTabClickCountRef.current = 0;
    if (settingsTabClickTimerRef.current !== null) {
      clearTimeout(settingsTabClickTimerRef.current);
      settingsTabClickTimerRef.current = null;
    }
  }, []);

  /**
   * Switches to the Settings tab and counts rapid consecutive clicks; 5 clicks
   * within a 3-second window unlock the hidden `AdvancedOptionsOverlay`.
   */
  const handleSettingsTabClick = useCallback(() => {
    if (advancedOptionsOpen) return;
    setActiveTab("settings");
    if (settingsTabClickTimerRef.current !== null) {
      clearTimeout(settingsTabClickTimerRef.current);
    }
    const nextCount = settingsTabClickCountRef.current + 1;
    if (nextCount >= 5) {
      settingsTabClickCountRef.current = 0;
      settingsTabClickTimerRef.current = null;
      setAdvancedOptionsOpen(true);
      return;
    }
    settingsTabClickCountRef.current = nextCount;
    settingsTabClickTimerRef.current = setTimeout(() => {
      settingsTabClickCountRef.current = 0;
      settingsTabClickTimerRef.current = null;
    }, 3000);
  }, [advancedOptionsOpen]);

  /**
   * Optimistically updates a hidden advanced-option flag in React state and
   * queues a serialized read-modify-write against `getConfig`/`setConfig`.
   */
  const updateAdvancedOption = useCallback(
    (
      key:
        | "per_profile_capture_resolution"
        | "show_hdr_option"
        | "auto_hdr"
        | "show_always_send_bridge_data",
      value: boolean
    ) => {
      if (key === "per_profile_capture_resolution") {
        setPerProfileCaptureResolution(value);
      } else if (key === "show_hdr_option") {
        setShowHdrOption(value);
      } else if (key === "auto_hdr") {
        setAutoHdr(value);
      } else if (key === "show_always_send_bridge_data") {
        setShowAlwaysSendBridgeData(value);
      }

      advancedSaveChainRef.current = advancedSaveChainRef.current.then(
        async () => {
          try {
            const latest = await getConfig();
            await setConfig({
              ...latest,
              [key]: value,
            });
            setStatusBanner({ text: "Applied", isError: false });
          } catch (e: unknown) {
            setStatusBanner({
              text: `Failed: ${getErrorMessage(e)}`,
              isError: true,
            });
          }
        }
      );
    },
    []
  );

  /**
   * Layered B / Cancel handler: dismisses the topmost open in-modal overlay
   * first (`dropdownPopup` -> `colorMatrixPopup` -> `advancedOptionsOpen`).
   * Only when no sub-overlay is active does it reopen Steam's Quick Access Menu
   * and close the settings modal.
   */
  const handleCloseAndReturnToQam = useCallback(() => {
    if (dropdownPopup) {
      closeDropdownPopup();
      return;
    }
    if (colorMatrixPopup) {
      closeColorMatrixPopup();
      return;
    }
    if (advancedOptionsOpen) {
      closeAdvancedOptions();
      return;
    }
    if (targetMenuStore?.OpenSideMenu) {
      targetMenuStore.OpenSideMenu(SideMenu.QuickAccess);
    } else {
      Navigation.OpenSideMenu(SideMenu.QuickAccess);
    }
    closeModal?.();
  }, [
    advancedOptionsOpen,
    closeAdvancedOptions,
    closeColorMatrixPopup,
    closeDropdownPopup,
    closeModal,
    colorMatrixPopup,
    dropdownPopup,
    targetMenuStore,
  ]);

  const getModalWindow = useCallback(
    () => modalHeaderRef.current?.ownerDocument?.defaultView ?? targetWindow,
    [targetWindow]
  );

  const customGameActive = Boolean(
    runningApp.appId && runningApp.appId !== "default" && hasExistingGameProfile
  );
  const resolvedGameLabel =
    profileDisplayName || runningApp.appName || `App ${runningApp.appId}`;

  const perGameTabLabel = customGameActive
    ? resolvedGameLabel
    : "Custom Game Profile";

  const runningGameToastText = customGameActive
    ? `${runningApp.appName || runningApp.appId} (${runningApp.appId})`
    : "Global profile in use";

  const hyperhdrAccessText = webUiInfo
    ? webUiInfo.http_port === webUiInfo.https_port
      ? `HyperHDR is accessible on http://${webUiInfo.ip}:${webUiInfo.http_port}`
      : `HyperHDR is accessible on http://${webUiInfo.ip}:${webUiInfo.http_port} and https://${webUiInfo.ip}:${webUiInfo.https_port}`
    : null;
  const isDebugFileController = Boolean(
    webUiInfo?.is_debug_file_controller ||
      webUiInfo?.controller_type?.toLowerCase() === "file"
  );

  return (
    <ModalRoot
      className="hyperled-modal-dialog"
      modalClassName="hyperled-modal-position"
      onCancel={handleCloseAndReturnToQam}
      closeModal={handleCloseAndReturnToQam}
    >
      {/* Scoped modal CSS overrides: strips Steam's default opaque dialog chrome
          and hardcoded max-width limits (which otherwise clip the modal at default
          UI scaling in Game Mode / Desktop Big Picture), tunes gamepad focus rings
          & scroll margins, lays out inline sliders with fixed label widths, and
          hides GabeCubeAura's injected weather bar. */}
      <style>{`
        .ModalOverlayBackground {
          background: transparent !important;
          background-color: transparent !important;
        }
        .ModalPosition:has(.hyperled-settings-modal) > div:has(.hyperled-settings-modal),
        .DialogContent:has(.hyperled-settings-modal),
        .DialogContent_InnerWidth:has(.hyperled-settings-modal),
        .GenericConfirmDialog:has(.hyperled-settings-modal),
        [class*="DialogContent"]:has(.hyperled-settings-modal),
        [class*="GenericConfirmDialog"]:has(.hyperled-settings-modal),
        .hyperled-modal-dialog,
        .hyperled-modal-dialog > div:has(.hyperled-settings-modal) {
          background: transparent !important;
          background-color: transparent !important;
          box-shadow: none !important;
          border: none !important;
          border-radius: 0 !important;
          padding: 0 !important;
          width: auto !important;
          min-width: 0 !important;
          max-width: none !important;
          height: auto !important;
          min-height: 0 !important;
          max-height: none !important;
          overflow: visible !important;
        }
        .hyperled-scroll-body [class*="PanelSectionTitle"],
        .hyperled-scroll-body .gamepaddialog_Field_S-_La,
        .hyperled-scroll-body > div > div > div {
          scroll-margin-top: 44px !important;
        }
        .hyperled-scroll-body .hyperled-transparent-field,
        .hyperled-scroll-body .gamepaddialog_Field_S-_La,
        .hyperled-scroll-body [class*="PanelSectionRow"],
        .hyperled-scroll-body button,
        .hyperled-scroll-body input,
        .hyperled-scroll-body [tabindex] {
          scroll-margin-bottom: 12px !important;
        }
        .hyperled-color-matrix-popup input,
        .hyperled-color-matrix-popup [class*="gamepaddialog_Field_"],
        .hyperled-color-matrix-popup [tabindex] {
          scroll-margin-top: 12px !important;
          scroll-margin-bottom: 12px !important;
        }
        .hyperled-transparent-field .gamepaddialog_Field_S-_La,
        .hyperled-transparent-field [class*="PanelSectionRow"],
        .hyperled-transparent-field [class*="gamepaddialog_Field_"],
        .hyperled-transparent-field > div,
        .hyperled-transparent-field > div > div,
        .hyperled-master-tab .gamepaddialog_Field_S-_La,
        .hyperled-master-tab [class*="PanelSectionRow"],
        .hyperled-master-tab [class*="gamepaddialog_Field_"] {
          background: transparent !important;
          background-color: transparent !important;
          box-shadow: none !important;
          border: none !important;
        }
        .hyperled-transparent-field:focus-within,
        .hyperled-transparent-field.gpfocuswithin,
        .hyperled-transparent-field .gamepaddialog_Field_S-_La.gpfocus,
        .hyperled-transparent-field .gamepaddialog_Field_S-_La.gpfocuswithin,
        .hyperled-transparent-field [class*="gamepaddialog_Field_"].gpfocus,
        .hyperled-transparent-field [class*="gamepaddialog_Field_"].gpfocuswithin,
        .hyperled-master-tab .gamepaddialog_Field_S-_La.gpfocus,
        .hyperled-master-tab .gamepaddialog_Field_S-_La.gpfocuswithin,
        .hyperled-master-tab .gamepaddialog_Field_S-_La:focus-within,
        .hyperled-master-tab [class*="gamepaddialog_Field_"].gpfocus,
        .hyperled-master-tab [class*="gamepaddialog_Field_"].gpfocuswithin,
        .hyperled-master-tab [class*="gamepaddialog_Field_"]:focus-within,
        .hyperled-master-tab [class*="PanelSectionRow"]:not(.hyperled-danger-row).gpfocuswithin,
        .hyperled-master-tab [class*="PanelSectionRow"]:not(.hyperled-danger-row):focus-within {
          background-color: rgba(255, 255, 255, 0.12) !important;
          box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.85) !important;
          border-radius: 6px !important;
        }
        .hyperled-transparent-field:has(.gpfocus),
        .hyperled-transparent-field:has(.gpfocuswithin) {
          background-color: rgba(255, 255, 255, 0.12) !important;
          box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.85) !important;
          border-radius: 6px !important;
        }
        .hyperled-master-tab .hyperled-rgb-matrix,
        .hyperled-color-matrix-popup .hyperled-rgb-matrix {
          background-color: rgba(0, 0, 0, 0.14) !important;
        }
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn),
        .hyperled-master-tab input[class*="DialogInput"],
        .hyperled-color-matrix-popup input[class*="DialogInput"] {
          background-color: rgba(255, 255, 255, 0.07) !important;
          color: #ffffff !important;
        }
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn).gpfocus,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn):focus,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn):focus-visible,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn).gpfocus *,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn):focus *,
        .hyperled-master-tab input[class*="DialogInput"].gpfocus,
        .hyperled-master-tab input[class*="DialogInput"]:focus,
        .hyperled-master-tab input[class*="DialogInput"]:focus-visible,
        .hyperled-color-matrix-popup input[class*="DialogInput"].gpfocus,
        .hyperled-color-matrix-popup input[class*="DialogInput"]:focus,
        .hyperled-color-matrix-popup input[class*="DialogInput"]:focus-visible,
        .hyperled-master-tab [class*="DialogDropDown"].gpfocus,
        .hyperled-master-tab [class*="DialogDropDown"].gpfocuswithin,
        .hyperled-master-tab [class*="DialogDropDown"].gpfocus *,
        .hyperled-master-tab [class*="DialogDropDown"].gpfocuswithin * {
          color: #ffffff !important;
        }
        .hyperled-color-matrix-popup input[class*="DialogInput"].gpfocus,
        .hyperled-color-matrix-popup input[class*="DialogInput"]:focus,
        .hyperled-color-matrix-popup input[class*="DialogInput"]:focus-visible {
          box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.85) !important;
        }
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled).gpfocus,
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled):focus,
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled):focus-visible,
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled).hyperled-focused,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled).gpfocus,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled):focus,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled):focus-visible,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled).hyperled-focused,
        .hyperled-settings-modal button.hyperled-dropdown-option.gpfocus,
        .hyperled-settings-modal button.hyperled-dropdown-option:focus,
        .hyperled-settings-modal button.hyperled-dropdown-option:focus-visible,
        .hyperled-settings-modal button.hyperled-dropdown-option.hyperled-focused {
          background: #ffffff !important;
          background-color: #ffffff !important;
          color: #0e141b !important;
        }
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled).gpfocus *,
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled):focus *,
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled):focus-visible *,
        .hyperled-settings-modal button.hyperled-action-btn:not(:disabled).hyperled-focused *,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled).gpfocus *,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled):focus *,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled):focus-visible *,
        .hyperled-settings-modal button.hyperled-dropdown-btn:not(:disabled).hyperled-focused *,
        .hyperled-settings-modal button.hyperled-dropdown-option.gpfocus *,
        .hyperled-settings-modal button.hyperled-dropdown-option:focus *,
        .hyperled-settings-modal button.hyperled-dropdown-option:focus-visible *,
        .hyperled-settings-modal button.hyperled-dropdown-option.hyperled-focused * {
          color: #0e141b !important;
        }
        .hyperled-inline-slider .gamepaddialog_Field_S-_La {
          display: flex !important;
          flex-direction: row !important;
          align-items: center !important;
          justify-content: space-between !important;
          gap: 12px !important;
          width: 100% !important;
        }
        .hyperled-inline-slider .gamepaddialog_FieldLabelRow_H9WOq {
          flex: 0 0 210px !important;
          min-width: 0 !important;
          margin-bottom: 0 !important;
        }
        .hyperled-inline-slider .gamepaddialog_FieldChildrenWithIcon_2ZQ9w,
        .hyperled-inline-slider .gamepaddialog_FieldChildrenInner_3N47t {
          flex: 1 1 auto !important;
          min-width: 140px !important;
        }
        .hyperled-settings-modal #gabecubeaura-weather-topbar {
          display: none !important;
        }
      `}</style>

      <DropdownOverlayContext.Provider value={setDropdownPopup}>
      <ColorMatrixOverlayContext.Provider value={setColorMatrixPopup}>
      <Focusable
        className="hyperled-settings-modal"
        flow-children="column"
        {...TRAP_FOCUS_NAV_PROPS}
        style={{
          position: "relative",
          width: "64vw",
          minWidth: "min(660px, calc(100vw - 48px))",
          maxWidth: "calc(100vw - 48px)",
          height: "76vh",
          minHeight: "min(480px, calc(100vh - 96px))",
          maxHeight: "calc(100vh - 96px)",
          boxSizing: "border-box",
          display: "flex",
          flexDirection: "column",
          backgroundColor: "rgba(14, 20, 27, 0.98)",
          borderRadius: "10px",
          border: "1px solid rgba(255, 255, 255, 0.14)",
          boxShadow: "0 12px 36px rgba(0, 0, 0, 0.65)",
          overflow: "hidden",
        }}
      >
        {/* Sticky Modal Header & Unified Tab Bar */}
        <div
          ref={modalHeaderRef}
          style={{
            flexShrink: 0,
            padding: "12px 16px 10px 16px",
            backgroundColor: "transparent",
            borderBottom: "1px solid rgba(255, 255, 255, 0.08)",
            display: "flex",
            flexDirection: "column",
            gap: "10px",
            pointerEvents: hasSubOverlay ? "none" : "auto",
          }}
        >
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              gap: "4px",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "10px",
                minWidth: 0,
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  minWidth: 0,
                  flex: 1,
                }}
              >
                <span
                  style={{
                    fontSize: "16px",
                    fontWeight: 700,
                    color: "#ffffff",
                    flexShrink: 0,
                  }}
                >
                  HyperLED
                </span>

                <div
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "5px",
                    padding: "2px 8px",
                    borderRadius: "4px",
                    fontSize: "11px",
                    fontWeight: 500,
                    lineHeight: 1.3,
                    minWidth: 0,
                    backgroundColor: "rgba(76, 175, 80, 0.2)",
                    border: "1px solid rgba(76, 175, 80, 0.5)",
                    color: "#a5d6a7",
                  }}
                >
                  {customGameActive ? (
                    <FaGamepad style={{ flexShrink: 0 }} />
                  ) : (
                    <FaPalette style={{ flexShrink: 0 }} />
                  )}
                  <span
                    style={{
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {runningGameToastText}
                  </span>
                </div>
              </div>

              {status && !colorMatrixPopup && <StatusBannerBadge status={status} />}
            </div>

            <div
              style={{
                fontSize: "10px",
                opacity: 0.72,
                lineHeight: 1.3,
              }}
            >
              {hyperhdrAccessText ?? "\u00a0"}
            </div>

            {isDebugFileController && (
              <div
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  alignSelf: "flex-start",
                  gap: "6px",
                  padding: "3px 8px",
                  borderRadius: "4px",
                  fontSize: "10.5px",
                  fontWeight: 600,
                  lineHeight: 1.3,
                  backgroundColor: "rgba(255, 183, 77, 0.16)",
                  border: "1px solid rgba(255, 183, 77, 0.45)",
                  color: "#ffb74d",
                }}
              >
                <FaExclamationTriangle style={{ flexShrink: 0 }} />
                <span>Please set up your LED controller in HyperHDR.</span>
              </div>
            )}

            <div
              style={{
                fontSize: "10px",
                opacity: 0.72,
                lineHeight: 1.3,
              }}
            >
              HyperHDR settings save and apply automatically 2 seconds after any change.
            </div>
          </div>

          <Focusable style={SEGMENT_TRACK_STYLE}>
            <SegmentButton
              selected={activeTab === "master"}
              autoFocus
              dataTab="master"
              onClick={() => {
                resetSettingsTabClicks();
                setActiveTab("master");
              }}
            >
              <FaPalette />
              <span>Global profile</span>
            </SegmentButton>
            <SegmentButton
              selected={activeTab === "per-game"}
              dataTab="per-game"
              onClick={() => {
                resetSettingsTabClicks();
                setActiveTab("per-game");
              }}
            >
              <FaGamepad />
              <span
                style={{
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {perGameTabLabel}
              </span>
            </SegmentButton>
            <SegmentButton
              selected={activeTab === "settings"}
              dataTab="settings"
              onClick={handleSettingsTabClick}
            >
              <FaSlidersH />
              <span>Settings</span>
            </SegmentButton>
          </Focusable>

          <div
            style={{
              marginTop: "-4px",
              padding: "4px 10px",
              borderRadius: "5px",
              backgroundColor: "rgba(0, 0, 0, 0.22)",
              border: "1px solid rgba(255, 255, 255, 0.07)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              flexWrap: "wrap",
              gap: "6px 12px",
            }}
          >
            <div
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "12px",
                flexShrink: 0,
              }}
            >
              <span
                style={{
                  fontSize: "10px",
                  fontWeight: 700,
                  letterSpacing: "0.06em",
                  lineHeight: 1.2,
                  textTransform: "uppercase",
                  color:
                    cpuUsage?.signal === "HDR"
                      ? "#74c0fc"
                      : cpuUsage?.signal === "SDR"
                        ? "#dce3ea"
                        : "rgba(255, 255, 255, 0.35)",
                  whiteSpace: "nowrap",
                }}
              >
                {cpuUsage?.signal ?? "HDR/SDR"}
              </span>
              <span
                style={{
                  width: "1px",
                  height: "11px",
                  backgroundColor: "rgba(255, 255, 255, 0.12)",
                  flexShrink: 0,
                }}
              />
              <span
                style={{
                  fontSize: "9.5px",
                  fontWeight: 700,
                  letterSpacing: "0.06em",
                  textTransform: "uppercase",
                  color: "rgba(255, 255, 255, 0.45)",
                  flexShrink: 0,
                }}
              >
                CPU
              </span>
            </div>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                flexWrap: "wrap",
                gap: "6px 12px",
                flex: 1,
                justifyContent: "flex-end",
              }}
            >
              <CpuProcessItem label="HyperHDR" stat={cpuUsage?.hyperhdr} />
              <span
                style={{
                  width: "1px",
                  height: "11px",
                  backgroundColor: "rgba(255, 255, 255, 0.12)",
                  flexShrink: 0,
                }}
              />
              <CpuProcessItem label="Bridge" stat={cpuUsage?.bridge} />
            </div>
          </div>
        </div>

        {/* Scrollable Tab Body */}
        <div
          ref={scrollBodyRef}
          className="hyperled-scroll-body"
          onFocusCapture={(e) =>
            ensureBottomFocusVisible(
              scrollBodyRef.current,
              e.target,
              '.hyperled-transparent-field, .hyperled-danger-btn, .gamepaddialog_Field_S-_La, [class*="PanelSectionRow"]'
            )
          }
          style={{
            position: "relative",
            flex: 1,
            minHeight: 0,
            overflowY: "auto",
            overflowAnchor: "none",
            scrollPaddingTop: "44px",
            scrollPaddingBottom: "20px",
            padding: "14px 16px 36px 16px",
            boxSizing: "border-box",
            pointerEvents: hasSubOverlay ? "none" : "auto",
          }}
        >
          {activeTab === "master" && (
            <MasterSettingsTabContent
              customGameActive={customGameActive}
              customGameLabel={resolvedGameLabel}
              showHdrOption={showHdrOption}
              perProfileCaptureResolution={perProfileCaptureResolution}
              showAutorestartNote={hyperhdrBuild === "normal"}
              getModalWindow={getModalWindow}
            />
          )}
          {activeTab === "per-game" && (
            <PerGameTabContent
              runningApp={runningApp}
              onProfilePresenceChange={handleProfilePresenceChange}
              showHdrOption={showHdrOption}
              perProfileCaptureResolution={perProfileCaptureResolution}
              showAutorestartNote={hyperhdrBuild === "normal"}
              getModalWindow={getModalWindow}
            />
          )}
          {activeTab === "settings" && (
            <SettingsTabContent
              onCloseModal={() => closeModal?.()}
              perProfileCaptureResolution={perProfileCaptureResolution}
              showAlwaysSendBridgeData={showAlwaysSendBridgeData}
              onHyperhdrBuildChange={setHyperhdrBuild}
              getModalWindow={getModalWindow}
            />
          )}
        </div>

        {/* In-Modal Advanced / Hidden Options Overlay */}
        {advancedOptionsOpen && (
          <AdvancedOptionsOverlay
            perProfileCaptureResolution={perProfileCaptureResolution}
            showHdrOption={showHdrOption}
            autoHdr={autoHdr}
            showAlwaysSendBridgeData={showAlwaysSendBridgeData}
            onChangePerProfileCaptureResolution={(v) =>
              updateAdvancedOption("per_profile_capture_resolution", v)
            }
            onChangeShowHdrOption={(v) =>
              updateAdvancedOption("show_hdr_option", v)
            }
            onChangeAutoHdr={(v) =>
              updateAdvancedOption("auto_hdr", v)
            }
            onChangeShowAlwaysSendBridgeData={(v) =>
              updateAdvancedOption("show_always_send_bridge_data", v)
            }
            webUiInfo={webUiInfo}
            onCloseModal={() => closeModal?.()}
            onClose={closeAdvancedOptions}
          />
        )}

        {/* In-Modal Dropdown Selection Overlay */}
        {dropdownPopup && (
          <DropdownSelectOverlay
            request={dropdownPopup}
            onClose={closeDropdownPopup}
          />
        )}

        {/* In-Modal Color Calibration Matrix Overlay */}
        {colorMatrixPopup && (
          <ColorMatrixOverlay
            request={colorMatrixPopup}
            onClose={closeColorMatrixPopup}
          />
        )}
      </Focusable>
      </ColorMatrixOverlayContext.Provider>
      </DropdownOverlayContext.Provider>
    </ModalRoot>
  );
}

