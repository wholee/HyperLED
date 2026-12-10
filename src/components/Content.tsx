/**
 * Quick Access Menu (QAM) panel for HyperLED.
 *
 * Provides live service controls for the HyperHDR daemon and Gamescope capture
 * bridge, quick autostart/undocked toggles, a launcher for the centered
 * `HyperledSettingsModal`, and an inline error banner.
 */
import { useEffect, useRef, useState } from "react";
import { addEventListener, removeEventListener } from "@decky/api";
import { ButtonItem, PanelSection, PanelSectionRow, ToggleField, showModal } from "@decky/ui";
import { FaCog, FaExclamationCircle } from "react-icons/fa";
import { getBackgroundEffectStatus, getBridgeStatus, startHyperhdr, statusPipe, statusRunning, stopHyperhdr, togglePipe } from "../api";
import { HyperledSettingsModal } from "./HyperledSettingsModal";
import { setStatusBanner, useStatusBanner } from "./StatusBanner";
import { StatusDot } from "./common/Controls";
import { STATUS_POLL_MS } from "../constants";
import { usePluginConfigDraft, useRunningAppInfo } from "../hooks/usePluginState";
import { BackgroundEffectStatus, BridgeStatus, PluginStatusSnapshot } from "../types";
import { getErrorMessage } from "../utils/normalize";
import { closeAllSideMenus, resolveModalTarget, suppressModalOpenSounds } from "../utils/steamUi";

export function Content() {
  const status = useStatusBanner();
  const runningApp = useRunningAppInfo();
  const [running, setRunning] = useState(false);
  const [pipe, setPipe] = useState(false);
  const [bridgeStatus, setBridgeStatus] = useState<BridgeStatus | null>(null);
  const [bgEffectStatus, setBgEffectStatus] = useState<BackgroundEffectStatus>({
    active: false,
    source_name: "",
    is_default: true,
  });
  const [hyperhdrBusy, setHyperhdrBusy] = useState(false);
  const [pipeBusy, setPipeBusy] = useState(false);

  const mountedRef = useRef(true);
  // Synchronous mirrors of busy state so both toggle handlers and the 2.5s
  // status poller can skip stale overwrites while an RPC is in flight.
  const hyperhdrBusyRef = useRef(false);
  const pipeBusyRef = useRef(false);
  // Guards against launching duplicate settings modals on rapid double-taps.
  const openSettingsTimerRef = useRef<ReturnType<typeof setTimeout> | null>(
    null
  );
  const settingsModalMountedRef = useRef(false);

  const { draft, updateDraft } = usePluginConfigDraft();

  // Subscribe to backend status push events and keep a slow fallback poll while
  // the QAM is open. Keyed on `runningApp.appId` so switching games triggers an
  // immediate refresh (per-game profiles can toggle background effects or capture).
  useEffect(() => {
    mountedRef.current = true;

    const applyStatusSnapshot = (
      isRunning: boolean,
      bStatus: BridgeStatus,
      bgStatus: BackgroundEffectStatus,
      respectBusy: boolean
    ) => {
      if (!mountedRef.current) return;
      if (!respectBusy || !hyperhdrBusyRef.current) {
        setRunning(isRunning);
      }
      if (!respectBusy || !pipeBusyRef.current) {
        setPipe(bStatus.running);
        setBridgeStatus(bStatus);
      }
      setBgEffectStatus(bgStatus);
    };

    const handleStatusEvent = (payload: PluginStatusSnapshot) => {
      if (!payload || !payload.bridge || !payload.bg_effect) return;
      applyStatusSnapshot(
        Boolean(payload.running),
        payload.bridge,
        payload.bg_effect,
        true
      );
    };

    addEventListener("hyperled_status_changed", handleStatusEvent);

    async function initStatus() {
      try {
        const [isRunning, bStatus, bgStatus] = await Promise.all([
          statusRunning(),
          getBridgeStatus(),
          getBackgroundEffectStatus(),
        ]);
        applyStatusSnapshot(isRunning, bStatus, bgStatus, false);
      } catch {
        // Ignore initial status error
      }
    }

    void initStatus();

    const pollTimer = setInterval(() => {
      if (!mountedRef.current) return;
      void (async () => {
        try {
          const [isRunning, bStatus, bgStatus] = await Promise.all([
            statusRunning(),
            getBridgeStatus(),
            getBackgroundEffectStatus(),
          ]);
          applyStatusSnapshot(isRunning, bStatus, bgStatus, true);
        } catch {
          // Ignore transient polling errors
        }
      })();
    }, STATUS_POLL_MS);

    return () => {
      mountedRef.current = false;
      clearInterval(pollTimer);
      removeEventListener("hyperled_status_changed", handleStatusEvent);
    };
  }, [runningApp.appId]);

  useEffect(() => {
    return () => {
      if (openSettingsTimerRef.current !== null) {
        clearTimeout(openSettingsTimerRef.current);
        openSettingsTimerRef.current = null;
      }
    };
  }, []);

  // Optimistically flips the HyperHDR toggle, calls start/stop, and reconciles
  // against `statusRunning()` in `finally` so UI always reflects daemon truth.
  const handleHyperhdrToggle = async (v: boolean) => {
    if (hyperhdrBusyRef.current) return;
    hyperhdrBusyRef.current = true;
    setHyperhdrBusy(true);
    setRunning(v);
    try {
      if (v) {
        await startHyperhdr();
      } else {
        await stopHyperhdr();
      }
      if (mountedRef.current) {
        setStatusBanner((prev) => (prev?.isError ? null : prev));
      }
    } catch (e: unknown) {
      if (mountedRef.current) {
        setStatusBanner({
          text: `HyperHDR ${v ? "start" : "stop"} failed: ${getErrorMessage(e)}`,
          isError: true,
        });
      }
    } finally {
      try {
        const active = await statusRunning();
        if (mountedRef.current) setRunning(active);
      } catch {
        if (mountedRef.current) setRunning(!v);
      }
      hyperhdrBusyRef.current = false;
      if (mountedRef.current) setHyperhdrBusy(false);
    }
  };

  // Same optimistic-update + authoritative-reconciliation pattern for the capture bridge.
  const handlePipeToggle = async (v: boolean) => {
    if (bgEffectStatus.active || pipeBusyRef.current) return;
    pipeBusyRef.current = true;
    setPipeBusy(true);
    setPipe(v);
    try {
      await togglePipe();
      if (mountedRef.current) {
        setStatusBanner((prev) => (prev?.isError ? null : prev));
      }
    } catch (e: unknown) {
      if (mountedRef.current) {
        setStatusBanner({
          text: `Gamescope Capture ${v ? "start" : "stop"} failed: ${getErrorMessage(e)}`,
          isError: true,
        });
      }
    } finally {
      try {
        const active = await statusPipe();
        if (mountedRef.current) setPipe(active);
      } catch {
        if (mountedRef.current) setPipe(!v);
      }
      pipeBusyRef.current = false;
      if (mountedRef.current) setPipeBusy(false);
    }
  };

  /**
   * Closes the QAM and mounts `HyperledSettingsModal` inside the visible Steam
   * `SP`/overlay window. Defers 16ms (~1 frame) so the button activation event
   * finishes before side menus close and focus transfers to the modal.
   */
  const openCenteredSettingsModal = () => {
    if (settingsModalMountedRef.current) {
      closeAllSideMenus();
      return;
    }
    if (openSettingsTimerRef.current !== null) {
      return;
    }

    const { browserWindow, menuStore } = resolveModalTarget();
    suppressModalOpenSounds(650);
    openSettingsTimerRef.current = setTimeout(() => {
      openSettingsTimerRef.current = null;
      if (!mountedRef.current || settingsModalMountedRef.current) {
        return;
      }

      // Defer closing side menus to `HyperledSettingsModal`'s post-mount effect
      // so Steam keeps ClientUI focused while the modal attaches its focus tree
      // instead of bouncing focus back to the running game.
      const modalElement = (
        <HyperledSettingsModal
          targetWindow={browserWindow}
          targetMenuStore={menuStore}
          onMountedChange={(mounted) => {
            settingsModalMountedRef.current = mounted;
          }}
        />
      );

      try {
        showModal(modalElement, browserWindow);
      } catch {
        // Fallback to Decky's default modal host if explicit BrowserWindow targeting fails.
        try {
          showModal(modalElement);
        } catch {
          settingsModalMountedRef.current = false;
        }
      }
    }, 16);
  };

  // When a HyperHDR background effect is active, the backend intentionally pauses
  // Gamescope capture; lock the capture toggle and surface which profile owns it.
  const bgLocked = Boolean(bgEffectStatus.active);
  const bgNote = bgEffectStatus.is_default
    ? "Background effect is in use for Global profile"
    : `Background effect is in use for ${bgEffectStatus.source_name}`;

  return (
    <>
      <PanelSection title="Services">
        <PanelSectionRow>
          <ToggleField
            bottomSeparator="none"
            label={
              <div style={{ display: "flex", alignItems: "center" }}>
                <StatusDot running={running} />
                <span>HyperHDR</span>
              </div>
            }
            description={running ? "Daemon active" : "Daemon stopped"}
            checked={running}
            disabled={hyperhdrBusy}
            onChange={handleHyperhdrToggle}
          />
        </PanelSectionRow>

        <PanelSectionRow>
          <ToggleField
            label="Autostart HyperHDR"
            checked={draft.autostartHyperhdr}
            onChange={(v) => updateDraft({ autostartHyperhdr: v }, true)}
          />
        </PanelSectionRow>

        <PanelSectionRow>
          <ToggleField
            bottomSeparator="none"
            label={
              <div style={{ display: "flex", alignItems: "center" }}>
                <StatusDot running={pipe} />
                <span>Gamescope Capture</span>
              </div>
            }
            description={
              bgLocked
                ? "Frame capture paused for background effect"
                : pipe
                ? bridgeStatus?.target
                  ? bridgeStatus.connected
                    ? `Connected to ${bridgeStatus.target}`
                    : `Connecting to ${bridgeStatus.target}...`
                  : "Streaming frames to FlatBuffers"
                : "Frame capture stopped"
            }
            checked={bgLocked ? false : pipe}
            disabled={pipeBusy || bgLocked}
            onChange={handlePipeToggle}
          />
          {bgLocked && (
            <div
              style={{
                fontSize: "11px",
                lineHeight: 1.35,
                opacity: 0.78,
                padding: "2px 0 6px 0",
                color: "#ffe082",
              }}
            >
              {bgNote}
            </div>
          )}
        </PanelSectionRow>

        <PanelSectionRow>
          <ToggleField
            label="Autostart Gamescope Capture"
            checked={draft.autostartBridge}
            onChange={(v) => updateDraft({ autostartBridge: v }, true)}
          />
        </PanelSectionRow>

        <PanelSectionRow>
          <ToggleField
            label="Disable when undocked"
            description="Stop HyperHDR and bridge when no external display is connected"
            checked={draft.disableWhenUndocked}
            onChange={(v) => updateDraft({ disableWhenUndocked: v }, true)}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Configuration">
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={openCenteredSettingsModal}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: "8px",
                fontWeight: 600,
              }}
            >
              <FaCog />
              <span>Settings</span>
            </div>
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      {status?.isError && (
        <PanelSection>
          <PanelSectionRow>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                padding: "8px 12px",
                borderRadius: "6px",
                fontSize: "12px",
                fontWeight: 500,
                backgroundColor: "rgba(244, 67, 54, 0.16)",
                border: "1px solid rgba(244, 67, 54, 0.45)",
                color: "#ff8a80",
              }}
            >
              <FaExclamationCircle style={{ flexShrink: 0 }} />
              <span>{status.text}</span>
            </div>
          </PanelSectionRow>
        </PanelSection>
      )}
    </>
  );
}

