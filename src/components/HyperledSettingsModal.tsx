/**
 * Root centered settings modal for HyperLED.
 *
 * Intentionally sized to a centered dialog (leaving the screen edges visible)
 * so users can watch live LED lighting changes against their game while tuning
 * color, smoothing, and blackbar parameters.
 *
 * Responsibilities:
 * - Coordinates the three tabs (`Global profile`, `Custom Game Profile`, `Settings`).
 * - Syncs plugin-level feature flags and Web UI info.
 * - Polls live HyperHDR & Bridge CPU telemetry every second.
 * - Tracks whether the currently running game has a saved custom profile so the
 *   active-profile indicator, tab label, and Global-profile edit lock stay in sync.
 * - Hosts in-modal stacked overlays (`DropdownSelectOverlay` and
 *   `ColorMatrixOverlay`) via React context with deterministic focus restoration.
 */
import { CSSProperties, useCallback, useEffect, useRef, useState } from "react";
import { Focusable, ModalRoot, Navigation, SideMenu } from "@decky/ui";
import { FaCheckCircle, FaExclamationCircle, FaExclamationTriangle, FaGamepad, FaLightbulb, FaPalette, FaSlidersH } from "react-icons/fa";
import { getConfig, getCpuUsage, getGameProfile, getHyperhdrWebUiInfo } from "../api";
import { useStatusBanner } from "./StatusBanner";
import { SegmentButton } from "./common/Controls";
import { ColorMatrixOverlayContext, DropdownOverlayContext } from "./common/OverlayContexts";
import { ColorMatrixOverlay, DropdownSelectOverlay } from "./overlays/Overlays";
import { MasterSettingsTabContent } from "./tabs/MasterSettingsTabContent";
import { PerGameTabContent } from "./tabs/PerGameTabContent";
import { LedHardwareTabContent } from "./tabs/LedHardwareTabContent";
import { SettingsTabContent } from "./tabs/SettingsTabContent";
import { SEGMENT_TRACK_STYLE, TRAP_FOCUS_NAV_PROPS } from "../constants";
import { useRunningAppInfo } from "../hooks/usePluginState";
import { ColorMatrixOverlayRequest, CpuUsageSnapshot, DropdownOverlayRequest, HyperhdrWebUiInfo, ProcessCpuStat, SettingsTabKey } from "../types";
import { ModalMenuStoreLike, closeAllSideMenus, ensureBottomFocusVisible } from "../utils/steamUi";

// Module-level cache prevents HyperHDR Web UI info from flashing blank on
// subsequent modal opens while the fresh lookup is in flight.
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
      <span style={{ color: valueColor, fontWeight: 600 }}>
        {formatCpuPct(stat, "current")}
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

const PROFILE_MARQUEE_GAP_PX = 36;
const PROFILE_MARQUEE_SPEED_PX_PER_SEC = 32;
// Hold still at the start for the first 24% of each loop before scrolling.
const PROFILE_MARQUEE_SCROLL_PHASE_RATIO = 0.76;

/**
 * Single-line label that stays static when it fits and smoothly marquee-scrolls
 * in a seamless loop (with a pause at the start) when long game titles exceed
 * the available width.
 *
 * Set `fillContainer={false}` inside centered containers (such as `SegmentButton`)
 * so non-overflowing labels shrink-wrap and stay centered instead of left-aligning.
 */
function ScrollingLabel({
  text,
  fillContainer = true,
  textStyle,
}: {
  text: string;
  fillContainer?: boolean;
  textStyle?: CSSProperties;
}) {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const measureRef = useRef<HTMLSpanElement | null>(null);
  const [marquee, setMarquee] = useState<{
    forText: string;
    overflowing: boolean;
    shiftPx: number;
  }>({ forText: text, overflowing: false, shiftPx: 0 });

  useEffect(() => {
    const viewportEl = viewportRef.current;
    const measureEl = measureRef.current;
    if (!viewportEl || !measureEl) return;

    let latestVw = viewportEl.clientWidth;
    let latestTw = measureEl.scrollWidth;

    const applyMeasurement = (vw: number, tw: number) => {
      if (vw <= 0 || tw <= 0) return;

      setMarquee((prev) => {
        const sameText = prev.forText === text;
        // Small hysteresis prevents 1-2px width fluctuations (e.g. CPU switching
        // between 1-digit and 2-digit percentages) from toggling marquee state.
        const nextOverflowing =
          sameText && prev.overflowing ? tw > vw - 2 : tw > vw + 1;
        const nextShift = nextOverflowing
          ? Number((tw + PROFILE_MARQUEE_GAP_PX).toFixed(2))
          : 0;
        if (
          sameText &&
          prev.overflowing === nextOverflowing &&
          Math.abs(prev.shiftPx - nextShift) < 0.5
        ) {
          return prev;
        }
        return {
          forText: text,
          overflowing: nextOverflowing,
          shiftPx: nextShift,
        };
      });
    };

    applyMeasurement(latestVw, latestTw);

    const win = viewportEl.ownerDocument.defaultView;
    const ObserverCtor = win?.ResizeObserver ?? ResizeObserver;
    if (typeof ObserverCtor === "undefined") return;

    const observer = new ObserverCtor((entries) => {
      for (const entry of entries) {
        if (entry.target === viewportEl) {
          latestVw = entry.contentRect.width;
        } else if (entry.target === measureEl) {
          latestTw = entry.contentRect.width;
        }
      }
      applyMeasurement(latestVw, latestTw);
    });
    observer.observe(viewportEl);
    observer.observe(measureEl);

    return () => {
      observer.disconnect();
    };
  }, [text]);

  const activeOverflow =
    marquee.forText === text && marquee.overflowing && marquee.shiftPx > 0;
  const scrollSeconds = activeOverflow
    ? Math.max(3.5, marquee.shiftPx / PROFILE_MARQUEE_SPEED_PX_PER_SEC)
    : 0;
  const totalDurationSeconds =
    scrollSeconds > 0 ? scrollSeconds / PROFILE_MARQUEE_SCROLL_PHASE_RATIO : 0;

  const resolvedTextStyle: CSSProperties = {
    display: "block",
    whiteSpace: "nowrap",
    ...textStyle,
  };

  return (
    <div
      ref={viewportRef}
      style={{
        display: "flex",
        alignItems: "center",
        alignSelf: "stretch",
        flex: fillContainer ? "1 1 0%" : "0 1 auto",
        minWidth: 0,
        overflow: "hidden",
        whiteSpace: "nowrap",
        fontSize: textStyle?.fontSize ?? "inherit",
        lineHeight: textStyle?.lineHeight ?? "inherit",
        ...(activeOverflow
          ? {
              maskImage:
                "linear-gradient(to right, #000 calc(100% - 14px), transparent 100%)",
              WebkitMaskImage:
                "linear-gradient(to right, #000 calc(100% - 14px), transparent 100%)",
            }
          : undefined),
      }}
    >
      <div
        key={text}
        style={{
          display: "inline-flex",
          alignItems: "center",
          whiteSpace: "nowrap",
          lineHeight: "inherit",
          willChange: activeOverflow ? "transform" : "auto",
          ["--hyperled-marquee-shift" as string]: `-${marquee.shiftPx}px`,
          animation:
            activeOverflow && totalDurationSeconds > 0
              ? `hyperled-profile-marquee ${totalDurationSeconds.toFixed(2)}s linear infinite`
              : "none",
        }}
      >
        <span ref={measureRef} style={resolvedTextStyle}>
          {text}
        </span>
        {activeOverflow && (
          <span
            aria-hidden="true"
            style={{
              ...resolvedTextStyle,
              paddingLeft: `${PROFILE_MARQUEE_GAP_PX}px`,
            }}
          >
            {text}
          </span>
        )}
      </div>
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
  const [perProfileCaptureResolution, setPerProfileCaptureResolution] =
    useState(false);
  const [dropdownPopup, setDropdownPopup] =
    useState<DropdownOverlayRequest | null>(null);
  const [colorMatrixPopup, setColorMatrixPopup] =
    useState<ColorMatrixOverlayRequest | null>(null);

  const modalHeaderRef = useRef<HTMLDivElement | null>(null);
  const scrollBodyRef = useRef<HTMLDivElement | null>(null);
  const pendingFocusRestoreRef = useRef<(() => HTMLElement | null) | null>(null);
  // True while the LED Hardware tab's full-screen LED picker is open. That
  // overlay owns the B button (hold 5s to exit), so the modal must ignore it.
  const ledPickerOpenRef = useRef(false);
  const handleLedPickerChange = useCallback((open: boolean) => {
    ledPickerOpenRef.current = open;
  }, []);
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
      onMountedChangeRef.current?.(false);
    };
  }, [targetMenuStore]);

  useEffect(() => {
    if (scrollBodyRef.current) {
      scrollBodyRef.current.scrollTop = 0;
    }
  }, [activeTab]);

  // Re-sync profile option flags whenever switching tabs so changes made in
  // Settings reflect immediately.
  useEffect(() => {
    let cancelled = false;
    void getConfig()
      .then((cfg) => {
        if (!cancelled) {
          setShowHdrOption(Boolean(cfg?.show_hdr_option));
          setPerProfileCaptureResolution(
            Boolean(cfg?.per_profile_capture_resolution)
          );
        }
      })
      .catch(() => {
        // Keep default state on error
      });
    return () => {
      cancelled = true;
    };
  }, [activeTab]);

  const refreshWebUiInfo = useCallback(() => {
    void getHyperhdrWebUiInfo()
      .then((info) => {
        if (info) {
          cachedHyperhdrWebUiInfo = info;
          setWebUiInfo(info);
        }
      })
      .catch(() => {
        // Keep existing Web UI info on transient lookup error
      });
  }, []);

  useEffect(() => {
    refreshWebUiInfo();
  }, [activeTab, refreshWebUiInfo]);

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
  // so the active-profile indicator, tab label, and Global-profile edit lock stay accurate.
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

  const hasSubOverlay = Boolean(dropdownPopup || colorMatrixPopup);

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

  /**
   * Layered B / Cancel handler: dismisses the topmost open in-modal overlay
   * first (`dropdownPopup` -> `colorMatrixPopup`). Only when no sub-overlay is
   * active does it reopen Steam's Quick Access Menu and close the settings modal.
   */
  const handleCloseAndReturnToQam = useCallback(() => {
    if (ledPickerOpenRef.current) {
      return;
    }
    if (dropdownPopup) {
      closeDropdownPopup();
      return;
    }
    if (colorMatrixPopup) {
      closeColorMatrixPopup();
      return;
    }
    if (targetMenuStore?.OpenSideMenu) {
      targetMenuStore.OpenSideMenu(SideMenu.QuickAccess);
    } else {
      Navigation.OpenSideMenu(SideMenu.QuickAccess);
    }
    closeModal?.();
  }, [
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
    ? resolvedGameLabel
    : "Global profile";

  const isDebugFileController = Boolean(
    webUiInfo?.is_debug_file_controller ||
      webUiInfo?.controller_type?.toLowerCase() === "file"
  );
  const showInlineSuccess = Boolean(
    status && !status.isError && !colorMatrixPopup
  );
  const showHeaderError = Boolean(
    status && status.isError && !colorMatrixPopup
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
        .hyperled-master-tab [class*="PanelSectionRow"]:not(.hyperled-danger-row):not(.hyperled-primary-row).gpfocuswithin,
        .hyperled-master-tab [class*="PanelSectionRow"]:not(.hyperled-danger-row):not(.hyperled-primary-row):focus-within {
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
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-primary-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn),
        .hyperled-master-tab input[class*="DialogInput"],
        .hyperled-color-matrix-popup input[class*="DialogInput"] {
          background-color: rgba(255, 255, 255, 0.07) !important;
          color: #ffffff !important;
        }
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-primary-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn).gpfocus,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-primary-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn):focus,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-primary-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn):focus-visible,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-primary-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn).gpfocus *,
        .hyperled-master-tab button[class*="DialogButton"]:not(.hyperled-segment-btn):not(.hyperled-danger-btn):not(.hyperled-primary-btn):not(.hyperled-action-btn):not(.hyperled-dropdown-btn):focus *,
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
        @keyframes hyperled-profile-marquee {
          0%, 24% {
            transform: translate3d(0, 0, 0);
          }
          100% {
            transform: translate3d(var(--hyperled-marquee-shift, 0px), 0, 0);
          }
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
        {/* Sticky Modal Header: Unified Tab Bar & Live Telemetry/Profile Bar */}
        <div
          ref={modalHeaderRef}
          style={{
            flexShrink: 0,
            padding: "12px 16px 10px 16px",
            backgroundColor: "transparent",
            borderBottom: "1px solid rgba(255, 255, 255, 0.08)",
            display: "flex",
            flexDirection: "column",
            gap: "6px",
            pointerEvents: hasSubOverlay ? "none" : "auto",
          }}
        >
          <Focusable style={SEGMENT_TRACK_STYLE}>
            <SegmentButton
              selected={activeTab === "master"}
              autoFocus
              dataTab="master"
              onClick={() => setActiveTab("master")}
            >
              <FaPalette style={{ display: "block", flexShrink: 0 }} />
              <span>Global profile</span>
            </SegmentButton>
            <SegmentButton
              selected={activeTab === "per-game"}
              dataTab="per-game"
              onClick={() => setActiveTab("per-game")}
            >
              <FaGamepad style={{ display: "block", flexShrink: 0 }} />
              {customGameActive ? (
                <ScrollingLabel
                  text={perGameTabLabel}
                  fillContainer={false}
                />
              ) : (
                <span
                  style={{
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {perGameTabLabel}
                </span>
              )}
            </SegmentButton>
            <SegmentButton
              selected={activeTab === "led-hardware"}
              dataTab="led-hardware"
              onClick={() => setActiveTab("led-hardware")}
            >
              <FaLightbulb style={{ display: "block", flexShrink: 0 }} />
              <span>LED Hardware</span>
            </SegmentButton>
            <SegmentButton
              selected={activeTab === "settings"}
              dataTab="settings"
              onClick={() => setActiveTab("settings")}
            >
              <FaSlidersH style={{ display: "block", flexShrink: 0 }} />
              <span>Settings</span>
            </SegmentButton>
          </Focusable>

          <div
            style={{
              height: "24px",
              padding: "0 10px",
              boxSizing: "border-box",
              borderRadius: "5px",
              backgroundColor: "rgba(0, 0, 0, 0.22)",
              border: "1px solid rgba(255, 255, 255, 0.07)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              flexWrap: "nowrap",
              gap: "14px",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                alignSelf: "stretch",
                gap: "10px",
                minWidth: 0,
                flex: 1,
              }}
            >
              <span
                style={{
                  display: "block",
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
                  flexShrink: 0,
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
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  alignSelf: "stretch",
                  gap: "5px",
                  minWidth: 0,
                  flex: 1,
                }}
              >
                {customGameActive ? (
                  <FaGamepad
                    style={{
                      display: "block",
                      fontSize: "11px",
                      color: "#81c784",
                      flexShrink: 0,
                    }}
                  />
                ) : (
                  <FaPalette
                    style={{
                      display: "block",
                      fontSize: "10px",
                      color: "#81c784",
                      flexShrink: 0,
                    }}
                  />
                )}
                <ScrollingLabel
                  text={runningGameToastText}
                  fillContainer
                  textStyle={{
                    fontSize: "10.5px",
                    fontWeight: 600,
                    lineHeight: 1.2,
                    color: "#a5d6a7",
                  }}
                />
              </div>
            </div>

            <div
              style={{
                position: "relative",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "flex-end",
                flexShrink: 0,
              }}
            >
              <div
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "10px",
                  visibility: showInlineSuccess ? "hidden" : "visible",
                }}
              >
                <span
                  style={{
                    fontSize: "9.5px",
                    fontWeight: 700,
                    letterSpacing: "0.06em",
                    lineHeight: 1.2,
                    textTransform: "uppercase",
                    color: "rgba(255, 255, 255, 0.45)",
                    flexShrink: 0,
                  }}
                >
                  CPU
                </span>
                <span
                  style={{
                    width: "1px",
                    height: "11px",
                    backgroundColor: "rgba(255, 255, 255, 0.12)",
                    flexShrink: 0,
                  }}
                />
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

              {showInlineSuccess && status && (
                <div
                  style={{
                    position: "absolute",
                    right: 0,
                    top: "50%",
                    transform: "translateY(-50%)",
                    maxWidth: "100%",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "5px",
                    padding: "1px 8px",
                    borderRadius: "3px",
                    fontSize: "10.5px",
                    fontWeight: 600,
                    lineHeight: 1.25,
                    backgroundColor: "rgba(76, 175, 80, 0.2)",
                    border: "1px solid rgba(76, 175, 80, 0.5)",
                    color: "#a5d6a7",
                    pointerEvents: "none",
                    boxSizing: "border-box",
                  }}
                >
                  <FaCheckCircle style={{ fontSize: "10px", flexShrink: 0 }} />
                  <span
                    style={{
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {status.text}
                  </span>
                </div>
              )}
            </div>
          </div>

          {showHeaderError && status && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "6px",
                padding: "4px 8px",
                borderRadius: "4px",
                fontSize: "11px",
                fontWeight: 500,
                lineHeight: 1.3,
                backgroundColor: "rgba(244, 67, 54, 0.16)",
                border: "1px solid rgba(244, 67, 54, 0.45)",
                color: "#ff8a80",
              }}
            >
              <FaExclamationCircle style={{ flexShrink: 0 }} />
              <span>{status.text}</span>
            </div>
          )}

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
              <span>Please configure your LED controller in the LED Hardware tab.</span>
            </div>
          )}
        </div>

        {/* Scrollable Tab Body */}
        <div
          ref={scrollBodyRef}
          className="hyperled-scroll-body"
          onFocusCapture={(e) =>
            ensureBottomFocusVisible(
              scrollBodyRef.current,
              e.target,
              '.hyperled-transparent-field, .hyperled-danger-btn, .hyperled-primary-btn, .gamepaddialog_Field_S-_La, [class*="PanelSectionRow"]'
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
              perProfileCaptureResolution={perProfileCaptureResolution}
              getModalWindow={getModalWindow}
            />
          )}
          {activeTab === "per-game" && (
            <PerGameTabContent
              runningApp={runningApp}
              onProfilePresenceChange={handleProfilePresenceChange}
              signal={cpuUsage?.signal ?? null}
              showHdrOption={showHdrOption}
              perProfileCaptureResolution={perProfileCaptureResolution}
              getModalWindow={getModalWindow}
            />
          )}
          {activeTab === "led-hardware" && (
            <LedHardwareTabContent
              onHardwareSaved={refreshWebUiInfo}
              onFullscreenPickerChange={handleLedPickerChange}
            />
          )}
          {activeTab === "settings" && (
            <SettingsTabContent
              onCloseModal={() => closeModal?.()}
              onPerProfileCaptureResolutionChange={setPerProfileCaptureResolution}
              onShowHdrOptionChange={setShowHdrOption}
              getModalWindow={getModalWindow}
            />
          )}
        </div>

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

