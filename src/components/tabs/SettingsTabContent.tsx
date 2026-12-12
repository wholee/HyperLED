/**
 * "Settings" tab inside `HyperledSettingsModal`.
 *
 * Manages plugin-wide configuration that is not scoped to a single game profile:
 * - **Capture Preferences**: Steam overlay exclusion, root-only Desktop Mode
 *   capture, Always Send Bridge Data, and global Capture Resolution (hidden
 *   here when per-profile capture resolution is enabled).
 * - **Startup Effect**: Global HyperHDR foreground boot animation, saved with
 *   its own 2-second debounce and unmount flush.
 * - **Logging & Updates**: Debug logging toggle and GitHub release updater with
 *   multi-fallback Decky Loader restart confirmation.
 */
import { CSSProperties, useCallback, useEffect, useRef, useState } from "react";
import { ConfirmModal, DialogButton, Field, Navigation, PanelSection, PanelSectionRow, ToggleField, showModal } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaCheckCircle, FaDownload, FaExclamationCircle, FaExternalLinkAlt, FaSyncAlt } from "react-icons/fa";
import { applyUpdate, checkForUpdates, formatLastChecked, getDesktopCaptureInfo, getKmsMonitors, getStartupEffect, getUpdateStatus, getWebUiLaunchUrl, restartDecky, saveStartupEffect } from "../../api";
import { HyperledDropdown } from "../common/Controls";
import { setStatusBanner } from "../StatusBanner";
import { CaptureResolutionField } from "../editor/CaptureControls";
import { EffectConfigSection } from "../editor/EffectConfigSection";
import { AUTO_APPLY_DEBOUNCE_MS, DEFAULT_FOREGROUND_EFFECT_CFG, KMS_MONITOR_POLICY_OPTIONS } from "../../constants";
import { useAvailableEffects, useHardwareInfo, usePluginConfigDraft } from "../../hooks/usePluginState";
import { ApplyUpdateResult, DropdownOptionEntry, EffectValue, HyperhdrForegroundEffectConfig, UpdateStatus } from "../../types";
import { getErrorMessage, normalizeForegroundEffectConfig, normalizeKmsMonitor } from "../../utils/normalize";

/**
 * Tab content for global plugin preferences, HDR signaling/options, startup
 * effect configuration, and updates.
 */
export function SettingsTabContent({
  onCloseModal,
  onPerProfileCaptureResolutionChange,
  onShowHdrOptionChange,
  getModalWindow,
}: {
  onCloseModal?: () => void;
  onPerProfileCaptureResolutionChange?: (enabled: boolean) => void;
  onShowHdrOptionChange?: (enabled: boolean) => void;
  getModalWindow?: () => Window | undefined;
}) {
  const { draft, draftRef, updateDraft, commitDraft } = usePluginConfigDraft();
  const effectOptions = useAvailableEffects();
  const hardwareInfo = useHardwareInfo();
  const [foregroundEffectCfg, setForegroundEffectCfg] =
    useState<HyperhdrForegroundEffectConfig>(DEFAULT_FOREGROUND_EFFECT_CFG);
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [applyingUpdate, setApplyingUpdate] = useState(false);
  const [isRootPlugin, setIsRootPlugin] = useState(false);
  const [desktopHasInternalPanel, setDesktopHasInternalPanel] = useState<
    boolean | null
  >(null);
  const [kmsMonitors, setKmsMonitors] = useState<string[]>([]);
  const [updateFeedback, setUpdateFeedback] = useState<{
    text: string;
    isError: boolean;
  } | null>(null);

  // Debounced auto-save refs for HyperHDR's global Startup Effect (separate from
  // `usePluginConfigDraft` because startup effect lives in HyperHDR's config).
  // `prevFgForRpcRef` keeps the last persisted config so `saveStartupEffect`
  // can pass both next & previous values for backend diffing.
  const fgInitializedRef = useRef(false);
  const fgMountedRef = useRef(true);
  const fgDirtyRef = useRef(false);
  const fgDebounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const fgLatestRef = useRef<HyperhdrForegroundEffectConfig>(
    DEFAULT_FOREGROUND_EFFECT_CFG
  );
  const prevFgForRpcRef = useRef<HyperhdrForegroundEffectConfig | undefined>(
    undefined
  );
  const lastSavedFgRef = useRef<string>("");

  /** Persists pending Startup Effect edits to HyperHDR and updates the status banner. */
  const commitForegroundEffect = useCallback(async (isUnmounting = false) => {
    if (fgDebounceTimerRef.current) {
      clearTimeout(fgDebounceTimerRef.current);
      fgDebounceTimerRef.current = null;
    }
    if (!fgInitializedRef.current || !fgDirtyRef.current) return;
    fgDirtyRef.current = false;

    const nextFg = fgLatestRef.current;
    const serialized = JSON.stringify(nextFg);
    if (serialized === lastSavedFgRef.current) return;

    const prevFg = prevFgForRpcRef.current;
    try {
      const msg = await saveStartupEffect(nextFg, prevFg);
      lastSavedFgRef.current = serialized;
      prevFgForRpcRef.current = { ...nextFg };
      if (!isUnmounting && fgMountedRef.current) {
        setStatusBanner({
          text: msg || "Applied Startup Effect settings",
          isError: false,
        });
      }
    } catch (e: unknown) {
      if (!isUnmounting && fgMountedRef.current) {
        setStatusBanner({
          text: `Apply failed: ${getErrorMessage(e)}`,
          isError: true,
        });
      }
    }
  }, []);

  const scheduleFgCommit = useCallback(() => {
    if (!fgInitializedRef.current) return;
    fgDirtyRef.current = true;
    if (fgDebounceTimerRef.current) {
      clearTimeout(fgDebounceTimerRef.current);
    }
    fgDebounceTimerRef.current = setTimeout(() => {
      fgDebounceTimerRef.current = null;
      void commitForegroundEffect(false);
    }, AUTO_APPLY_DEBOUNCE_MS);
  }, [commitForegroundEffect]);

  useEffect(() => {
    fgMountedRef.current = true;
    let cancelled = false;

    void getUpdateStatus()
      .then((st) => {
        if (!cancelled && fgMountedRef.current) {
          setUpdateStatus(st);
        }
      })
      .catch(() => {
        // Ignore initial update status load errors
      });

    void getDesktopCaptureInfo()
      .then((info) => {
        if (!cancelled && fgMountedRef.current) {
          const root = Boolean(info?.is_root);
          setIsRootPlugin(root);
          if (typeof info?.has_internal_panel === "boolean") {
            setDesktopHasInternalPanel(info.has_internal_panel);
          }
          if (root) {
            void getKmsMonitors()
              .then((monitors) => {
                if (!cancelled && fgMountedRef.current && Array.isArray(monitors)) {
                  setKmsMonitors(
                    monitors
                      .map((m) => (typeof m === "string" ? m.trim() : ""))
                      .filter(Boolean)
                  );
                }
              })
              .catch(() => {
                // Keep policy presets if live connector enumeration fails
              });
          }
        }
      })
      .catch(() => {
        // Ignore initial desktop capture capability check errors
      });

    void getStartupEffect()
      .then((data) => {
        if (cancelled || !fgMountedRef.current) return;
        const normFg = normalizeForegroundEffectConfig(data);
        fgLatestRef.current = normFg;
        lastSavedFgRef.current = JSON.stringify(normFg);
        prevFgForRpcRef.current = { ...normFg };
        setForegroundEffectCfg(normFg);
        fgInitializedRef.current = true;
      })
      .catch((e: unknown) => {
        if (!cancelled && fgMountedRef.current) {
          setStatusBanner({
            text: `Failed to load Startup Effect: ${getErrorMessage(e)}`,
            isError: true,
          });
        }
      });

    return () => {
      cancelled = true;
      fgMountedRef.current = false;
      if (fgDebounceTimerRef.current) {
        clearTimeout(fgDebounceTimerRef.current);
        fgDebounceTimerRef.current = null;
      }
      if (fgDirtyRef.current) {
        void commitForegroundEffect(true);
      }
    };
  }, [commitForegroundEffect]);

  const handleForegroundEffectChange = (next: EffectValue) => {
    if (!fgInitializedRef.current) return;
    const prevEnabled = fgLatestRef.current.enable;
    const updated: HyperhdrForegroundEffectConfig = {
      ...fgLatestRef.current,
      ...next,
      duration_ms: next.duration_ms ?? fgLatestRef.current.duration_ms,
    };
    fgLatestRef.current = updated;
    setForegroundEffectCfg(updated);

    if (prevEnabled !== updated.enable) {
      fgDirtyRef.current = true;
      void commitForegroundEffect(false);
    } else {
      scheduleFgCommit();
    }
  };

  const handleManualUpdateCheck = async () => {
    if (checkingUpdate || applyingUpdate) return;
    setCheckingUpdate(true);
    setUpdateFeedback(null);
    try {
      const res = await checkForUpdates(true);
      const refreshed = await getUpdateStatus().catch(() => null);
      if (fgMountedRef.current) {
        if (refreshed) {
          setUpdateStatus(refreshed);
        }
        setUpdateFeedback({
          text: res.message,
          isError: !res.success,
        });
      }
    } catch (e: unknown) {
      if (fgMountedRef.current) {
        setUpdateFeedback({
          text: `Update check failed: ${getErrorMessage(e)}`,
          isError: true,
        });
      }
    } finally {
      if (fgMountedRef.current) {
        setCheckingUpdate(false);
      }
    }
  };

  /**
   * Requests a Decky Loader restart using a 3-tier fallback chain to stay
   * compatible across Decky Loader versions:
   * 1. `window.DeckyBackend.call("updater/do_restart")` (newer Decky frontend API)
   * 2. `window.DeckyPluginLoader.callServerMethod("do_restart")` (legacy bridge)
   * 3. `restartDecky()` (HyperLED backend RPC fallback)
   */
  const requestDeckyRestart = async (): Promise<ApplyUpdateResult> => {
    const win = window as unknown as {
      DeckyBackend?: { call?: (route: string, ...args: unknown[]) => Promise<unknown> };
      DeckyPluginLoader?: {
        callServerMethod?: (method: string, args?: Record<string, unknown>) => Promise<unknown>;
      };
    };

    try {
      if (typeof win.DeckyBackend?.call === "function") {
        await win.DeckyBackend.call("updater/do_restart");
        return {
          success: true,
          restarting: true,
          message: "Restarting Decky Loader...",
        };
      }
    } catch {
      // Fall through to alternative restart methods
    }

    try {
      if (typeof win.DeckyPluginLoader?.callServerMethod === "function") {
        const result = (await win.DeckyPluginLoader.callServerMethod(
          "do_restart",
          {}
        )) as { success?: boolean } | undefined;
        if (!result || result.success !== false) {
          return {
            success: true,
            restarting: true,
            message: "Restarting Decky Loader...",
          };
        }
      }
    } catch {
      // Fall through to backend restart
    }

    try {
      return await restartDecky();
    } catch (e: unknown) {
      return {
        success: false,
        restarting: false,
        message: `Failed to restart Decky Loader: ${getErrorMessage(e)}`,
      };
    }
  };

  /**
   * Downloads and installs the latest GitHub release via the backend, refreshes
   * update status, and prompts the user with a `ConfirmModal` to restart Decky
   * Loader so the newly installed plugin bundle takes effect.
   */
  const handleApplyUpdate = async () => {
    if (applyingUpdate || checkingUpdate) return;
    setApplyingUpdate(true);
    setUpdateFeedback({
      text: "Downloading and installing update from GitHub...",
      isError: false,
    });
    try {
      const res = await applyUpdate();
      if (!fgMountedRef.current) return;
      setUpdateFeedback({
        text: res.message,
        isError: !res.success,
      });
      if (res.success) {
        const refreshed = await getUpdateStatus().catch(() => null);
        if (fgMountedRef.current && refreshed) {
          setUpdateStatus(refreshed);
        }
        const versionLabel = res.version ? `v${res.version}` : "the latest version";
        const targetWindow = getModalWindow?.();
        const confirmElement = (
          <ConfirmModal
            strTitle="Restart Decky Loader?"
            strDescription={`HyperLED has been updated to ${versionLabel}. Would you like to restart Decky Loader now to finish applying the update?`}
            strOKButtonText="Yes"
            strCancelButtonText="No"
            onOK={() => {
              void (async () => {
                const restartRes = await requestDeckyRestart();
                if (fgMountedRef.current) {
                  setUpdateFeedback({
                    text: restartRes.message,
                    isError: !restartRes.success,
                  });
                }
                try {
                  toaster.toast({
                    title: restartRes.restarting ? "Restarting Decky Loader" : "HyperLED Updated",
                    body: restartRes.message,
                    icon: restartRes.success ? <FaCheckCircle /> : <FaExclamationCircle />,
                    duration: 5000,
                    showToast: true,
                  });
                } catch {
                  // Ignore toaster errors
                }
                if (restartRes.restarting) {
                  setTimeout(() => {
                    onCloseModal?.();
                  }, 400);
                }
              })();
            }}
            onCancel={() => {
              if (fgMountedRef.current) {
                setUpdateFeedback({
                  text: `Updated to ${versionLabel}. Restart Decky Loader when ready to finish applying.`,
                  isError: false,
                });
              }
            }}
          />
        );
        try {
          showModal(confirmElement, targetWindow);
        } catch {
          showModal(confirmElement);
        }
      }
    } catch (e: unknown) {
      if (fgMountedRef.current) {
        setUpdateFeedback({
          text: `Update failed: ${getErrorMessage(e)}`,
          isError: true,
        });
      }
    } finally {
      if (fgMountedRef.current) {
        setApplyingUpdate(false);
      }
    }
  };

  const [openingWebSetup, setOpeningWebSetup] = useState(false);

  const handleOpenLocalWebSetup = async () => {
    if (openingWebSetup) return;
    setOpeningWebSetup(true);
    try {
      const res = await getWebUiLaunchUrl("led-hardware");
      const targetUrl = res?.url;
      if (!targetUrl) {
        throw new Error("Local Web UI URL unavailable");
      }
      onCloseModal?.();
      try {
        Navigation.CloseSideMenus();
      } catch {
        // Ignore if side menus are already closed
      }
      setTimeout(() => {
        try {
          Navigation.NavigateToExternalWeb(targetUrl);
        } catch {
          window.open(targetUrl, "_blank");
        }
      }, 50);
    } catch (e: unknown) {
      setStatusBanner({
        text: `Failed opening Local Web UI: ${getErrorMessage(e)}`,
        isError: true,
      });
    } finally {
      if (fgMountedRef.current) {
        setOpeningWebSetup(false);
      }
    }
  };

  const actionBtnStyle: CSSProperties = {
    minWidth: "168px",
    width: "auto",
    height: "38px",
    margin: 0,
    padding: "0 14px",
    fontSize: "13px",
    fontWeight: 600,
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    gap: "6px",
  };

  const hasInternalPanel =
    hardwareInfo?.has_internal_panel ?? desktopHasInternalPanel ?? true;
  const rawSelectedKmsMonitor = normalizeKmsMonitor(draft.kmsMonitor);
  const selectedKmsMonitor =
    !hasInternalPanel && rawSelectedKmsMonitor === "internal"
      ? "auto"
      : rawSelectedKmsMonitor;
  const kmsMonitorOptions: DropdownOptionEntry[] =
    KMS_MONITOR_POLICY_OPTIONS.filter(
      (opt) => hasInternalPanel || opt.data !== "internal"
    );
  for (const conn of kmsMonitors) {
    if (
      (!hasInternalPanel && conn.toLowerCase() === "internal") ||
      kmsMonitorOptions.some((o) => o.data === conn)
    ) {
      continue;
    }
    kmsMonitorOptions.push({ data: conn, label: conn });
  }
  if (!kmsMonitorOptions.some((o) => o.data === selectedKmsMonitor)) {
    kmsMonitorOptions.push({
      data: selectedKmsMonitor,
      label: selectedKmsMonitor,
    });
  }

  return (
    <div style={{ paddingTop: "2px" }}>
      <PanelSection>
        <PanelSectionRow>
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              gap: "4px",
              fontSize: "12px",
              opacity: 0.85,
              lineHeight: 1.45,
              overflowWrap: "break-word",
            }}
          >
            <div>
              HyperHDR settings save and apply automatically 2 seconds after any change.
            </div>
          </div>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Capture Preferences">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Exclude Steam Overlay"
              description="Send game video data without SteamUI overlays"
              checked={draft.excludeSteamOverlay}
              onChange={(v) => updateDraft({ excludeSteamOverlay: v }, true)}
            />
          </div>
        </PanelSectionRow>

        {isRootPlugin && (
          <>
            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <ToggleField
                  label="Desktop Mode Capture"
                  description="Continue capturing when switching from Gaming Mode to Desktop Mode"
                  checked={draft.desktopModeCapture}
                  onChange={(v) => updateDraft({ desktopModeCapture: v }, true)}
                />
              </div>
            </PanelSectionRow>

            {draft.desktopModeCapture && (
              <PanelSectionRow>
                <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                  <Field
                    label="Desktop Mode Monitor"
                    description="Display output captured via DRM/KMS in Desktop Mode"
                  >
                    <HyperledDropdown
                      label="Desktop Mode Monitor"
                      rgOptions={kmsMonitorOptions}
                      selectedOption={selectedKmsMonitor}
                      onChange={(opt) =>
                        updateDraft(
                          { kmsMonitor: normalizeKmsMonitor(opt.data) },
                          true
                        )
                      }
                    />
                  </Field>
                </div>
              </PanelSectionRow>
            )}
          </>
        )}

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Always Send Bridge Data"
              description="Keep streaming screen frames even when LEDs are turned off for the active profile"
              checked={draft.alwaysSendBridgeData}
              onChange={(v) => updateDraft({ alwaysSendBridgeData: v }, true)}
            />
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Enable per profile capture resolution"
              description="Configure Capture Resolution separately for Global and Custom Game profiles"
              checked={draft.perProfileCaptureResolution}
              onChange={(v) => {
                onPerProfileCaptureResolutionChange?.(v);
                updateDraft({ perProfileCaptureResolution: v }, true);
              }}
            />
          </div>
        </PanelSectionRow>

        {!draft.perProfileCaptureResolution && (
          <CaptureResolutionField
            width={draft.width}
            height={draft.height}
            onWidthChange={(v) => updateDraft({ width: v })}
            onHeightChange={(v) => updateDraft({ height: v })}
            onCommit={() => void commitDraft(draftRef.current)}
          />
        )}
      </PanelSection>

      <PanelSection title="HDR">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Automatic HDR detection & tone mapping"
              description="Detect 10-bit PQ/HLG HDR from capture bridge and automatically toggle HDR-to-SDR tone mapping for Global profile and games without a custom override"
              checked={draft.autoHdr}
              onChange={(v) => updateDraft({ autoHdr: v }, true)}
            />
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Enable per-game HDR override"
              description="Show a manual HDR-to-SDR tone mapping toggle in Custom Game Profile to override Automatic HDR"
              checked={draft.showHdrOption}
              onChange={(v) => {
                onShowHdrOptionChange?.(v);
                updateDraft({ showHdrOption: v }, true);
              }}
            />
          </div>
        </PanelSectionRow>
      </PanelSection>

      <EffectConfigSection
        title="Startup Effect"
        enableLabel="Enable Startup Effect"
        enableDescription="Play an effect or solid color when HyperHDR starts (shared across all profiles)"
        effectLabel="Effect"
        effectDescription="Built-in HyperHDR animation or solid color played at startup"
        value={foregroundEffectCfg}
        effectOptions={effectOptions}
        showDuration={true}
        onChange={handleForegroundEffectChange}
      />

      <PanelSection title="Desktop Mode & Web Setup">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Desktop Mode Tray Icon"
              description="Show a HyperLED icon in the SteamOS Desktop Mode system tray to open LED hardware, 2D layout, and profile setup in a browser when Decky is unavailable or only accessible in Big Picture Mode"
              checked={draft.desktopTrayIcon}
              onChange={(v) => updateDraft({ desktopTrayIcon: v }, true)}
            />
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <Field
              label="Local Web Setup"
              description="Open HyperLED's authenticated local browser interface (127.0.0.1:8095)"
            >
              <DialogButton
                disabled={openingWebSetup}
                onClick={() => void handleOpenLocalWebSetup()}
                style={actionBtnStyle}
              >
                <FaExternalLinkAlt />
                <span>{openingWebSetup ? "Opening..." : "Open Web Setup"}</span>
              </DialogButton>
            </Field>
          </div>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Logging">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Debug Logging"
              description="Write verbose plugin, HyperHDR, and bridge logs to the Decky plugin log"
              checked={draft.debugLogging}
              onChange={(v) => updateDraft({ debugLogging: v }, true)}
            />
          </div>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Updates">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Automatic Update Check"
              description="Automatically check the GitHub repository for plugin updates"
              checked={draft.autoCheckUpdates}
              onChange={(v) => updateDraft({ autoCheckUpdates: v }, true)}
            />
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Notify if Updates Available"
              description="Show a toast notification when an update is detected and every third bootup"
              checked={draft.notifyUpdates}
              onChange={(v) => updateDraft({ notifyUpdates: v }, true)}
            />
          </div>
        </PanelSectionRow>

        {updateStatus?.update_available && (
          <PanelSectionRow>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "10px",
                padding: "10px 12px",
                borderRadius: "6px",
                fontSize: "12px",
                lineHeight: 1.4,
                backgroundColor: "rgba(26, 159, 255, 0.14)",
                border: "1px solid rgba(26, 159, 255, 0.45)",
                color: "#bfe3ff",
                width: "100%",
                boxSizing: "border-box",
              }}
            >
              <div style={{ minWidth: 0, flex: 1 }}>
                <div style={{ fontWeight: 700, color: "#ffffff" }}>
                  Update Available: v{updateStatus.available_version}
                </div>
                <div style={{ opacity: 0.85, fontSize: "11px" }}>
                  Installed: v{updateStatus.current_version} · Source: github.com/{updateStatus.repo}
                </div>
              </div>
              <DialogButton
                disabled={applyingUpdate || checkingUpdate || !updateStatus.download_url}
                onClick={handleApplyUpdate}
                style={{
                  ...actionBtnStyle,
                  backgroundColor: "rgba(26, 159, 255, 0.28)",
                  border: "1px solid rgba(26, 159, 255, 0.65)",
                }}
              >
                <FaDownload />
                <span>{applyingUpdate ? "Updating..." : "Apply Update"}</span>
              </DialogButton>
            </div>
          </PanelSectionRow>
        )}

        {updateFeedback && (
          <PanelSectionRow>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                padding: "8px 10px",
                borderRadius: "6px",
                fontSize: "12px",
                lineHeight: 1.4,
                backgroundColor: updateFeedback.isError
                  ? "rgba(244, 67, 54, 0.14)"
                  : "rgba(76, 175, 80, 0.14)",
                border: updateFeedback.isError
                  ? "1px solid rgba(244, 67, 54, 0.4)"
                  : "1px solid rgba(76, 175, 80, 0.4)",
                color: updateFeedback.isError ? "#ff8a80" : "#a5d6a7",
                width: "100%",
                boxSizing: "border-box",
              }}
            >
              {updateFeedback.isError ? (
                <FaExclamationCircle style={{ flexShrink: 0 }} />
              ) : (
                <FaCheckCircle style={{ flexShrink: 0 }} />
              )}
              <span>{updateFeedback.text}</span>
            </div>
          </PanelSectionRow>
        )}

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <Field
              label="Check for Updates"
              description={
                `Installed: v${updateStatus?.current_version ?? "..."} · Automatic updates will be done once a month` +
                (updateStatus?.last_update_check
                  ? ` (Last checked: ${formatLastChecked(updateStatus.last_update_check)})`
                  : "")
              }
            >
              <DialogButton
                disabled={checkingUpdate || applyingUpdate}
                onClick={handleManualUpdateCheck}
                style={actionBtnStyle}
              >
                <FaSyncAlt />
                <span>{checkingUpdate ? "Checking..." : "Check for Updates"}</span>
              </DialogButton>
            </Field>
          </div>
        </PanelSectionRow>
      </PanelSection>
    </div>
  );
}

