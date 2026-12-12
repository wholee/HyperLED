/**
 * "Custom Game Profile" tab inside `HyperledSettingsModal`.
 *
 * Manages per-game HyperHDR overrides for the currently running app
 * (`runningApp.appId`). When a game has no saved profile yet (`exists === false`),
 * only a "Create Profile" button is shown while Global profile remains active.
 * Clicking "Create Profile" persists a new override seeded from the Global
 * profile, live-applies it, reveals the per-game settings editor, and notifies
 * the parent modal via `onProfilePresenceChange` so the header badge updates and
 * Global-profile edits lock out.
 *
 * Deleting the override reverts the running game to the inherited Global
 * profile and returns this tab to the "Create Profile" button state.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { PanelSection, PanelSectionRow, ToggleField, showModal } from "@decky/ui";
import { FaPlus, FaTrash } from "react-icons/fa";
import { applyGameProfile, applyProfileToGame, deleteGameProfile, getGameProfile, saveGameProfile } from "../../api";
import { setStatusBanner } from "../StatusBanner";
import { DangerActionButton, PrimaryActionButton } from "../common/Controls";
import { CaptureResolutionField, TargetFpsControl } from "../editor/CaptureControls";
import { EffectConfigSection } from "../editor/EffectConfigSection";
import { HyperhdrVisualSettingsEditor } from "../editor/HyperhdrVisualSettingsEditor";
import { LoadGameProfileModal, LoadSavedProfileRow } from "../overlays/LoadGameProfileModal";
import { AUTO_APPLY_DEBOUNCE_MS, DEFAULT_BACKGROUND_EFFECT_CFG, DEFAULT_BLACKBORDER_CFG, DEFAULT_COLOR_CFG, DEFAULT_SMOOTHING_CFG, INITIAL_DRAFT, MAX_HEIGHT, MAX_WIDTH, withAutorestartNote } from "../../constants";
import { useAvailableEffects } from "../../hooks/usePluginState";
import { EffectValue, GameProfileSummary, HyperhdrBackgroundEffectConfig, HyperhdrBlackborderConfig, HyperhdrColorConfig, HyperhdrSmoothingConfig } from "../../types";
import { getErrorMessage, normalizeBackgroundEffectConfig, normalizeBlackborderConfig, normalizeColorConfig, normalizeSmoothingConfig, parseIntInRange } from "../../utils/normalize";

/**
 * Tab content for creating, editing, copying, and removing a per-game HyperHDR
 * profile bound to `runningApp`.
 */
export function PerGameTabContent({
  runningApp,
  onProfilePresenceChange,
  signal,
  showHdrOption,
  perProfileCaptureResolution,
  showAutorestartNote,
  getModalWindow,
}: {
  runningApp: { appId: string; appName: string };
  onProfilePresenceChange: (exists: boolean, resolvedName?: string) => void;
  signal: "HDR" | "SDR" | null;
  showHdrOption: boolean;
  perProfileCaptureResolution: boolean;
  showAutorestartNote: boolean;
  getModalWindow?: () => Window | undefined;
}) {
  const effectOptions = useAvailableEffects();
  const [loadedAppId, setLoadedAppId] = useState<string>("");
  const [selectedAppId, setSelectedAppId] = useState<string>("");
  const [gameName, setGameName] = useState<string>("");
  const [profileSavedOnDisk, setProfileSavedOnDisk] = useState<boolean>(false);
  const [enabled, setEnabled] = useState<boolean>(true);
  const [hdr, setHdr] = useState<boolean>(false);
  const [captureWidth, setCaptureWidth] = useState<string>(INITIAL_DRAFT.width);
  const [captureHeight, setCaptureHeight] = useState<string>(
    INITIAL_DRAFT.height
  );
  const [colorCfg, setColorCfg] =
    useState<HyperhdrColorConfig>(DEFAULT_COLOR_CFG);
  const [smoothingCfg, setSmoothingCfg] =
    useState<HyperhdrSmoothingConfig>(DEFAULT_SMOOTHING_CFG);
  const [blackborderCfg, setBlackborderCfg] =
    useState<HyperhdrBlackborderConfig>(DEFAULT_BLACKBORDER_CFG);
  const [backgroundEffectCfg, setBackgroundEffectCfg] =
    useState<HyperhdrBackgroundEffectConfig>(DEFAULT_BACKGROUND_EFFECT_CFG);
  const [busy, setBusy] = useState(false);

  const tabRootRef = useRef<HTMLDivElement | null>(null);
  // Refs coordinating debounced auto-save and unmount flushing (mirrors
  // MasterSettingsTabContent: `latestRef` avoids stale closures, `lastSavedRef`
  // deduplicates writes, `dirtyRef` triggers a flush on tab switch/unmount, and
  // `profileSavedRef` ensures auto-save only runs for explicitly created profiles).
  const initializedRef = useRef(false);
  const profileSavedRef = useRef(false);
  const mountedRef = useRef(true);
  const dirtyRef = useRef(false);
  const loadReqIdRef = useRef(0);
  const pendingFocusTransitionRef = useRef<"created" | "deleted" | null>(null);
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latestRef = useRef({
    appId: "",
    gameName: "",
    enabled: true,
    hdr: false,
    captureWidth: INITIAL_DRAFT.width,
    captureHeight: INITIAL_DRAFT.height,
    color: DEFAULT_COLOR_CFG,
    smoothing: DEFAULT_SMOOTHING_CFG,
    blackborder: DEFAULT_BLACKBORDER_CFG,
    backgroundEffect: DEFAULT_BACKGROUND_EFFECT_CFG,
  });
  const lastSavedRef = useRef<string>("");

  const showHdrOptionRef = useRef(showHdrOption);
  showHdrOptionRef.current = showHdrOption;
  const perProfileCaptureResolutionRef = useRef(perProfileCaptureResolution);
  perProfileCaptureResolutionRef.current = perProfileCaptureResolution;

  /**
   * Persists edits to an existing per-game profile override and live-applies
   * them to HyperHDR.
   */
  const commitPerGame = useCallback(
    async (isUnmounting = false) => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      if (
        !initializedRef.current ||
        !profileSavedRef.current ||
        !dirtyRef.current
      ) {
        return;
      }
      const {
        appId,
        gameName: currentName,
        enabled: isEnabled,
        hdr: isHdr,
        captureWidth: rawCapW,
        captureHeight: rawCapH,
        color,
        smoothing,
        blackborder,
        backgroundEffect,
      } = latestRef.current;
      if (!appId || appId === "default") return;

      dirtyRef.current = false;

      let capWidthVal: number | undefined;
      let capHeightVal: number | undefined;
      if (perProfileCaptureResolutionRef.current) {
        const parsedW = parseIntInRange(rawCapW, 1, MAX_WIDTH);
        const parsedH = parseIntInRange(rawCapH, 1, MAX_HEIGHT);
        if (parsedW === null || parsedH === null) {
          if (!isUnmounting && mountedRef.current) {
            setStatusBanner({
              text: `Resolution must be between 1×1 and ${MAX_WIDTH}×${MAX_HEIGHT}`,
              isError: true,
            });
          }
          return;
        }
        capWidthVal = parsedW;
        capHeightVal = parsedH;
      }

      const serialized = JSON.stringify(latestRef.current);
      if (serialized === lastSavedRef.current) return;
      const resolvedName = currentName.trim() || `App ${appId}`;

      try {
        await saveGameProfile(
          appId,
          resolvedName,
          color,
          blackborder,
          undefined,
          isEnabled,
          smoothing,
          backgroundEffect,
          showHdrOptionRef.current ? isHdr : false,
          capWidthVal,
          capHeightVal
        );
        lastSavedRef.current = serialized;
        const msg = await applyGameProfile(appId);
        if (!isUnmounting && mountedRef.current) {
          profileSavedRef.current = true;
          setProfileSavedOnDisk(true);
          onProfilePresenceChange(true, resolvedName);
          setStatusBanner({ text: msg || "Applied", isError: false });
        }
      } catch (e: unknown) {
        const errMsg = `Apply failed: ${getErrorMessage(e)}`;
        if (!isUnmounting && mountedRef.current) {
          setStatusBanner({
            text: errMsg,
            isError: true,
          });
        }
      }
    },
    [onProfilePresenceChange]
  );

  const scheduleCommit = useCallback(() => {
    if (!initializedRef.current || !profileSavedRef.current) return;
    dirtyRef.current = true;
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      void commitPerGame(false);
    }, AUTO_APPLY_DEBOUNCE_MS);
  }, [commitPerGame]);

  const loadProfile = useCallback(
    async (appId: string, fallbackName?: string, manageBusy = true) => {
      if (!appId || appId === "default") return;
      const reqId = ++loadReqIdRef.current;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      dirtyRef.current = false;
      initializedRef.current = false;
      if (manageBusy) {
        setBusy(true);
      }

      try {
        const data = await getGameProfile(appId, fallbackName);
        if (!mountedRef.current || reqId !== loadReqIdRef.current) return;
        const resolvedName =
          data.name || fallbackName || `App ${data.app_id}`;
        const exists = Boolean(data.exists);
        const isEnabled = data.enabled !== false;
        const isHdr = Boolean(data.hdr);
        const capW = String(data.capture_width ?? INITIAL_DRAFT.width);
        const capH = String(data.capture_height ?? INITIAL_DRAFT.height);
        const normColor = normalizeColorConfig(data.color);
        const normSmoothing = normalizeSmoothingConfig(data.smoothing);
        const normBb = normalizeBlackborderConfig(data.blackborderdetector);
        const normBg = normalizeBackgroundEffectConfig(data.backgroundEffect);

        latestRef.current = {
          appId: data.app_id,
          gameName: resolvedName,
          enabled: isEnabled,
          hdr: isHdr,
          captureWidth: capW,
          captureHeight: capH,
          color: normColor,
          smoothing: normSmoothing,
          blackborder: normBb,
          backgroundEffect: normBg,
        };
        lastSavedRef.current = exists ? JSON.stringify(latestRef.current) : "";
        profileSavedRef.current = exists;

        setSelectedAppId(data.app_id);
        setLoadedAppId(data.app_id);
        setGameName(resolvedName);
        setProfileSavedOnDisk(exists);
        onProfilePresenceChange(exists, resolvedName);
        setEnabled(isEnabled);
        setHdr(isHdr);
        setCaptureWidth(capW);
        setCaptureHeight(capH);
        setColorCfg(normColor);
        setSmoothingCfg(normSmoothing);
        setBlackborderCfg(normBb);
        setBackgroundEffectCfg(normBg);
        initializedRef.current = true;
      } catch (e: unknown) {
        if (mountedRef.current && reqId === loadReqIdRef.current) {
          setSelectedAppId(appId);
          setLoadedAppId(appId);
          setGameName(fallbackName || `App ${appId}`);
          setStatusBanner({
            text: `Failed to load profile: ${getErrorMessage(e)}`,
            isError: true,
          });
        }
      } finally {
        if (manageBusy && mountedRef.current && reqId === loadReqIdRef.current) {
          setBusy(false);
        }
      }
    },
    [onProfilePresenceChange]
  );

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      if (dirtyRef.current && profileSavedRef.current) {
        void commitPerGame(true);
      }
    };
  }, [commitPerGame]);

  // Reload whenever the foreground game changes; when returning to SteamOS Home
  // (`runningApp.appId` empty), cancel any pending debounce and reset to idle state.
  useEffect(() => {
    if (runningApp.appId && runningApp.appId !== "default") {
      void loadProfile(runningApp.appId, runningApp.appName);
    } else {
      loadReqIdRef.current += 1;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      dirtyRef.current = false;
      initializedRef.current = false;
      profileSavedRef.current = false;
      pendingFocusTransitionRef.current = null;
      latestRef.current.appId = "";
      latestRef.current.hdr = false;
      latestRef.current.captureWidth = INITIAL_DRAFT.width;
      latestRef.current.captureHeight = INITIAL_DRAFT.height;
      lastSavedRef.current = "";
      setLoadedAppId("");
      setSelectedAppId("");
      setGameName("");
      setEnabled(true);
      setHdr(false);
      setCaptureWidth(INITIAL_DRAFT.width);
      setCaptureHeight(INITIAL_DRAFT.height);
      setProfileSavedOnDisk(false);
      onProfilePresenceChange(false);
    }
  }, [
    runningApp.appId,
    runningApp.appName,
    loadProfile,
    onProfilePresenceChange,
  ]);

  const hasRunningGame = Boolean(
    runningApp.appId && runningApp.appId !== "default"
  );
  const isLoadingInitial = hasRunningGame && loadedAppId !== runningApp.appId;

  // Keep gamepad focus inside the tab body when transitioning between the
  // single "Create Profile" button and the full profile editor.
  useEffect(() => {
    if (busy || isLoadingInitial || !pendingFocusTransitionRef.current) return;
    const transition = pendingFocusTransitionRef.current;
    if (
      (transition === "created" && !profileSavedOnDisk) ||
      (transition === "deleted" && profileSavedOnDisk)
    ) {
      return;
    }
    pendingFocusTransitionRef.current = null;
    const t = setTimeout(() => {
      const rootEl = tabRootRef.current;
      if (!rootEl?.isConnected) return;
      const target =
        transition === "deleted"
          ? rootEl.querySelector<HTMLElement>(
              "button.hyperled-primary-btn:not(:disabled)"
            )
          : rootEl.querySelector<HTMLElement>(
              "button:not(:disabled), input:not(:disabled), [tabindex='0']"
            );
      target?.focus({ preventScroll: true });
    }, 25);
    return () => clearTimeout(t);
  }, [busy, isLoadingInitial, profileSavedOnDisk]);

  /**
   * Explicitly creates and activates a custom game profile for the running game,
   * seeded with the latest inherited Global profile values.
   */
  const handleCreateProfile = async () => {
    const appId = selectedAppId || runningApp.appId;
    if (!appId || appId === "default" || busy) return;
    const reqId = ++loadReqIdRef.current;
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    dirtyRef.current = false;
    setBusy(true);

    try {
      const fallbackName = gameName || runningApp.appName;
      const data = await getGameProfile(appId, fallbackName);
      if (!mountedRef.current || reqId !== loadReqIdRef.current) return;

      const resolvedName =
        data.name || fallbackName || `App ${data.app_id}`;
      const isEnabled = data.enabled !== false;
      const isHdr = Boolean(data.hdr);
      const capW = String(data.capture_width ?? INITIAL_DRAFT.width);
      const capH = String(data.capture_height ?? INITIAL_DRAFT.height);
      const normColor = normalizeColorConfig(data.color);
      const normSmoothing = normalizeSmoothingConfig(data.smoothing);
      const normBb = normalizeBlackborderConfig(data.blackborderdetector);
      const normBg = normalizeBackgroundEffectConfig(data.backgroundEffect);

      let capWidthVal: number | undefined;
      let capHeightVal: number | undefined;
      if (perProfileCaptureResolutionRef.current) {
        const parsedW = parseIntInRange(capW, 1, MAX_WIDTH);
        const parsedH = parseIntInRange(capH, 1, MAX_HEIGHT);
        if (parsedW !== null && parsedH !== null) {
          capWidthVal = parsedW;
          capHeightVal = parsedH;
        }
      }

      if (!data.exists) {
        await saveGameProfile(
          data.app_id,
          resolvedName,
          normColor,
          normBb,
          undefined,
          isEnabled,
          normSmoothing,
          normBg,
          showHdrOptionRef.current ? isHdr : false,
          capWidthVal,
          capHeightVal
        );
      }
      await applyGameProfile(data.app_id);
      if (!mountedRef.current || reqId !== loadReqIdRef.current) return;

      latestRef.current = {
        appId: data.app_id,
        gameName: resolvedName,
        enabled: isEnabled,
        hdr: isHdr,
        captureWidth: capW,
        captureHeight: capH,
        color: normColor,
        smoothing: normSmoothing,
        blackborder: normBb,
        backgroundEffect: normBg,
      };
      lastSavedRef.current = JSON.stringify(latestRef.current);
      dirtyRef.current = false;
      profileSavedRef.current = true;
      initializedRef.current = true;

      setSelectedAppId(data.app_id);
      setLoadedAppId(data.app_id);
      setGameName(resolvedName);
      setEnabled(isEnabled);
      setHdr(isHdr);
      setCaptureWidth(capW);
      setCaptureHeight(capH);
      setColorCfg(normColor);
      setSmoothingCfg(normSmoothing);
      setBlackborderCfg(normBb);
      setBackgroundEffectCfg(normBg);
      pendingFocusTransitionRef.current = "created";
      setProfileSavedOnDisk(true);
      onProfilePresenceChange(true, resolvedName);
      setStatusBanner({
        text: `Created profile for ${resolvedName}`,
        isError: false,
      });
    } catch (e: unknown) {
      if (mountedRef.current && reqId === loadReqIdRef.current) {
        setStatusBanner({
          text: `Failed to create profile: ${getErrorMessage(e)}`,
          isError: true,
        });
      }
    } finally {
      if (mountedRef.current && reqId === loadReqIdRef.current) {
        setBusy(false);
      }
    }
  };

  const handleOffToggle = (offSelected: boolean) => {
    const nextEnabled = !offSelected;
    latestRef.current.enabled = nextEnabled;
    setEnabled(nextEnabled);
    scheduleCommit();
  };

  const isHdrSignal = signal === "HDR";

  const handleHdrToggle = (nextHdr: boolean) => {
    if (!isHdrSignal) return;
    latestRef.current.hdr = nextHdr;
    setHdr(nextHdr);
    scheduleCommit();
  };

  const handleCaptureWidthChange = (nextWidth: string) => {
    latestRef.current.captureWidth = nextWidth;
    setCaptureWidth(nextWidth);
    scheduleCommit();
  };

  const handleCaptureHeightChange = (nextHeight: string) => {
    latestRef.current.captureHeight = nextHeight;
    setCaptureHeight(nextHeight);
    scheduleCommit();
  };

  const handleCaptureResolutionCommit = () => {
    if (dirtyRef.current) {
      void commitPerGame(false);
    }
  };

  const handleColorChange = (next: HyperhdrColorConfig) => {
    latestRef.current.color = next;
    setColorCfg(next);
    scheduleCommit();
  };

  const handleSmoothingChange = (next: HyperhdrSmoothingConfig) => {
    latestRef.current.smoothing = next;
    setSmoothingCfg(next);
    scheduleCommit();
  };

  const handleBlackborderChange = (next: HyperhdrBlackborderConfig) => {
    latestRef.current.blackborder = next;
    setBlackborderCfg(next);
    scheduleCommit();
  };

  const handleBackgroundEffectChange = (next: EffectValue) => {
    const prevEnabled = latestRef.current.backgroundEffect.enable;
    const updated: HyperhdrBackgroundEffectConfig = {
      enable: next.enable,
      type: next.type,
      effect: next.effect,
      color: next.color,
    };
    latestRef.current.backgroundEffect = updated;
    setBackgroundEffectCfg(updated);

    // Apply Background Effect enable/disable immediately so Gamescope capture
    // pauses or resumes without waiting for the 2-second debounce.
    if (prevEnabled !== updated.enable) {
      dirtyRef.current = true;
      void commitPerGame(false);
    } else {
      scheduleCommit();
    }
  };

  const handleLoadAndApplyFromSource = useCallback(
    async (source: GameProfileSummary) => {
      if (!selectedAppId || selectedAppId === "default") return;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      dirtyRef.current = false;
      setBusy(true);
      try {
        const msg = await applyProfileToGame(
          source.app_id,
          selectedAppId,
          gameName || `App ${selectedAppId}`
        );
        if (!mountedRef.current) return;
        await loadProfile(selectedAppId, gameName, false);
        if (!mountedRef.current) return;
        setStatusBanner({
          text:
            msg ||
            `Applied ${source.name || source.app_id} to ${gameName || selectedAppId}`,
          isError: false,
        });
      } catch (e: unknown) {
        if (mountedRef.current) {
          setStatusBanner({
            text: `Apply failed: ${getErrorMessage(e)}`,
            isError: true,
          });
        }
      } finally {
        if (mountedRef.current) {
          setBusy(false);
        }
      }
    },
    [selectedAppId, gameName, loadProfile]
  );

  const openLoadProfileModal = () => {
    if (!selectedAppId || !profileSavedOnDisk) return;
    const targetWindow = getModalWindow?.();
    const modalElement = (
      <LoadGameProfileModal
        targetAppId={selectedAppId}
        targetGameLabel={gameName || `App ${selectedAppId}`}
        onSelectSource={(source) => void handleLoadAndApplyFromSource(source)}
      />
    );
    try {
      showModal(modalElement, targetWindow);
    } catch {
      showModal(modalElement);
    }
  };

  /**
   * Cancels pending debounced edits, deletes the game's custom profile on disk,
   * unlocks Global profile editing in the parent modal, and returns the tab to
   * the "Create Profile" button state.
   */
  const handleDelete = async () => {
    if (!selectedAppId) return;
    loadReqIdRef.current += 1;
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    dirtyRef.current = false;
    profileSavedRef.current = false;
    setBusy(true);
    try {
      const targetName = gameName || `App ${selectedAppId}`;
      await deleteGameProfile(selectedAppId);
      if (!mountedRef.current) return;
      setProfileSavedOnDisk(false);
      onProfilePresenceChange(false);
      if (runningApp.appId && runningApp.appId !== "default") {
        await loadProfile(runningApp.appId, runningApp.appName, false);
        pendingFocusTransitionRef.current = "deleted";
      } else {
        setLoadedAppId("");
        setSelectedAppId("");
        setGameName("");
      }
      if (mountedRef.current) {
        setStatusBanner({
          text: `Removed profile for ${targetName}`,
          isError: false,
        });
      }
    } catch (e: unknown) {
      if (mountedRef.current) {
        const errMsg = `Delete failed: ${getErrorMessage(e)}`;
        setStatusBanner({
          text: errMsg,
          isError: true,
        });
      }
    } finally {
      if (mountedRef.current) {
        setBusy(false);
      }
    }
  };

  const displayGameLabel =
    gameName || runningApp.appName || selectedAppId || runningApp.appId;
  const hasActiveProfile = Boolean(
    hasRunningGame && !isLoadingInitial && selectedAppId && profileSavedOnDisk
  );
  const isOff = !enabled;

  return (
    <div ref={tabRootRef} className="hyperled-master-tab">
      <PanelSection title="Custom Game Profile">
        <PanelSectionRow>
          <div
            style={{
              fontSize: "12px",
              opacity: 0.85,
              lineHeight: 1.45,
              padding: "4px 0",
              overflowWrap: "break-word",
            }}
          >
            {!hasRunningGame ? (
              "Overrides Global profile for individual games and automatically restores Global profile when exiting a game."
            ) : isLoadingInitial || profileSavedOnDisk ? (
              <>
                Overrides Global profile while playing{" "}
                <strong>{displayGameLabel}</strong> (Global profile is
                automatically restored when exiting the game).
              </>
            ) : (
              <>
                No custom profile for <strong>{displayGameLabel}</strong> —
                Global profile is currently in use.
              </>
            )}
          </div>
        </PanelSectionRow>

        {!hasRunningGame ? (
          <PanelSectionRow>
            <div
              style={{
                padding: "8px 10px",
                borderRadius: "6px",
                fontSize: "12px",
                lineHeight: 1.4,
                backgroundColor: "rgba(255, 193, 7, 0.14)",
                border: "1px solid rgba(255, 193, 7, 0.4)",
                color: "#ffe082",
              }}
            >
              Launch a game to configure its Custom Game Profile.
            </div>
          </PanelSectionRow>
        ) : isLoadingInitial ? (
          <PanelSectionRow>
            <div style={{ fontSize: "12px", opacity: 0.75, padding: "4px 0" }}>
              Loading profile...
            </div>
          </PanelSectionRow>
        ) : !profileSavedOnDisk ? (
          <PanelSectionRow className="hyperled-primary-row">
            <PrimaryActionButton
              disabled={busy}
              onClick={() => void handleCreateProfile()}
            >
              <FaPlus />
              <span>{busy ? "Creating Profile..." : "Create Profile"}</span>
            </PrimaryActionButton>
          </PanelSectionRow>
        ) : (
          <>
            <LoadSavedProfileRow
              description={`Copy settings from Global profile or another game to ${displayGameLabel}`}
              disabled={busy}
              onClick={openLoadProfileModal}
            />

            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <ToggleField
                  label="Off"
                  description={`Turn off LED output for ${displayGameLabel}`}
                  checked={isOff}
                  onChange={handleOffToggle}
                />
              </div>
            </PanelSectionRow>
            {!isOff && (
              <>
                {showHdrOption && (
                  <PanelSectionRow>
                    <div
                      className="hyperled-transparent-field"
                      style={{ width: "100%", opacity: isHdrSignal ? 1 : 0.55 }}
                    >
                      <ToggleField
                        disabled={!isHdrSignal}
                        label="HDR"
                        description={
                          isHdrSignal
                            ? withAutorestartNote(
                                `Enable HyperHDR HDR-to-SDR tone mapping for ${displayGameLabel}.`,
                                showAutorestartNote
                              )
                            : signal === "SDR"
                              ? "HDR-to-SDR tone mapping is disabled while receiving an SDR signal. Switch to an HDR source to enable."
                              : "HDR-to-SDR tone mapping is disabled because no active HDR signal is detected."
                        }
                        checked={hdr}
                        onChange={handleHdrToggle}
                      />
                    </div>
                  </PanelSectionRow>
                )}
                <TargetFpsControl />
                {perProfileCaptureResolution && (
                  <CaptureResolutionField
                    width={captureWidth}
                    height={captureHeight}
                    onWidthChange={handleCaptureWidthChange}
                    onHeightChange={handleCaptureHeightChange}
                    onCommit={handleCaptureResolutionCommit}
                  />
                )}
              </>
            )}
          </>
        )}
      </PanelSection>

      {hasActiveProfile && !isOff && (
        <>
          <EffectConfigSection
            title="Background Effect"
            enableLabel="Enable Background Effect"
            enableDescription="Play an effect or solid color instead of screen capture (pauses Gamescope Capture while enabled)"
            effectLabel="Effect"
            effectDescription="HyperHDR effect or solid color used for background fallback"
            value={backgroundEffectCfg}
            effectOptions={effectOptions}
            onChange={handleBackgroundEffectChange}
          />

          <HyperhdrVisualSettingsEditor
            color={colorCfg}
            smoothing={smoothingCfg}
            blackborder={blackborderCfg}
            showAutorestartNote={showAutorestartNote}
            onChangeColor={handleColorChange}
            onChangeSmoothing={handleSmoothingChange}
            onChangeBlackborder={handleBlackborderChange}
          />
        </>
      )}

      {hasActiveProfile && (
        <PanelSection>
          <PanelSectionRow className="hyperled-danger-row">
            <DangerActionButton
              disabled={busy}
              onClick={() => void handleDelete()}
            >
              <FaTrash />
              <span>Remove {displayGameLabel} custom settings</span>
            </DangerActionButton>
          </PanelSectionRow>
        </PanelSection>
      )}
    </div>
  );
}

