/**
 * "Global profile" (`app_id: "default"`) tab inside `HyperledSettingsModal`.
 *
 * Configures the baseline HyperHDR profile used on the SteamOS Home UI and for
 * any game without its own Custom Game Profile. All visual edits are debounced
 * (`AUTO_APPLY_DEBOUNCE_MS`) and automatically saved + live-applied to HyperHDR,
 * with any pending changes flushed on unmount.
 *
 * When a running game already has a saved Custom Game Profile (`customGameActive`),
 * editing is locked out here so live Global changes cannot clash with the active
 * game's live HyperHDR state.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { PanelSection, PanelSectionRow, ToggleField, showModal } from "@decky/ui";
import { applyGameProfile, applyProfileToGame, getGameProfile, saveGameProfile } from "../../api";
import { setStatusBanner } from "../StatusBanner";
import { CaptureResolutionField, TargetFpsControl } from "../editor/CaptureControls";
import { EffectConfigSection } from "../editor/EffectConfigSection";
import { LoadSavedProfileRow } from "../overlays/LoadGameProfileModal";
import { HyperhdrVisualSettingsEditor } from "../editor/HyperhdrVisualSettingsEditor";
import { LoadGameProfileModal } from "../overlays/LoadGameProfileModal";
import { AUTO_APPLY_DEBOUNCE_MS, DEFAULT_BACKGROUND_EFFECT_CFG, DEFAULT_BLACKBORDER_CFG, DEFAULT_COLOR_CFG, DEFAULT_SMOOTHING_CFG, INITIAL_DRAFT, MAX_HEIGHT, MAX_WIDTH, withAutorestartNote } from "../../constants";
import { useAvailableEffects } from "../../hooks/usePluginState";
import { EffectValue, GameProfileSummary, HyperhdrBackgroundEffectConfig, HyperhdrBlackborderConfig, HyperhdrColorConfig, HyperhdrSmoothingConfig } from "../../types";
import { getErrorMessage, normalizeBackgroundEffectConfig, normalizeBlackborderConfig, normalizeColorConfig, normalizeSmoothingConfig, parseIntInRange } from "../../utils/normalize";

/**
 * Tab content for viewing, editing, and copying into the Global (`"default"`)
 * HyperHDR profile.
 */
export function MasterSettingsTabContent({
  customGameActive,
  customGameLabel,
  signal,
  showHdrOption,
  perProfileCaptureResolution,
  showAutorestartNote,
  getModalWindow,
}: {
  customGameActive: boolean;
  customGameLabel: string;
  signal: "HDR" | "SDR" | null;
  showHdrOption: boolean;
  perProfileCaptureResolution: boolean;
  showAutorestartNote: boolean;
  getModalWindow?: () => Window | undefined;
}) {
  const effectOptions = useAvailableEffects();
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

  // Refs coordinating debounced auto-save and unmount flushing:
  // - `initializedRef`: blocks commits until the initial profile load finishes.
  // - `dirtyRef`: tracks unsaved edits so unmounting flushes them immediately.
  // - `latestRef`: mutable mirror of form state read by async/timer callbacks.
  // - `lastSavedRef`: serialized snapshot used to skip redundant backend writes.
  const initializedRef = useRef(false);
  const mountedRef = useRef(true);
  const dirtyRef = useRef(false);
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latestRef = useRef({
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
   * Persists the current Global profile draft to disk and live-applies it to
   * HyperHDR. Called either by the 2-second debounce timer, immediately on
   * discrete toggles (e.g. Background Effect enable), or on unmount (`isUnmounting`).
   */
  const commitMasterSettings = useCallback(async (isUnmounting = false) => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    if (!initializedRef.current || !dirtyRef.current) return;
    dirtyRef.current = false;

    const {
      enabled: isEnabled,
      hdr: isHdr,
      captureWidth: rawCapW,
      captureHeight: rawCapH,
      color,
      smoothing,
      blackborder,
      backgroundEffect,
    } = latestRef.current;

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

    // When the hidden per-profile HDR option is off, always persist `hdr: false`.
    try {
      await saveGameProfile(
        "default",
        "Global profile",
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
      const msg = await applyGameProfile("default");
      if (!isUnmounting && mountedRef.current) {
        setStatusBanner({
          text: msg || "Applied Global profile",
          isError: false,
        });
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
  }, []);

  const scheduleCommit = useCallback(() => {
    if (!initializedRef.current) return;
    dirtyRef.current = true;
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      void commitMasterSettings(false);
    }, AUTO_APPLY_DEBOUNCE_MS);
  }, [commitMasterSettings]);

  const loadMasterSettingsProfile = useCallback(async () => {
    initializedRef.current = false;
    try {
      const data = await getGameProfile("default", "Global profile");
      if (!mountedRef.current) return;
      const isEnabled = data.enabled !== false;
      const isHdr = Boolean(data.hdr);
      const capW = String(data.capture_width ?? INITIAL_DRAFT.width);
      const capH = String(data.capture_height ?? INITIAL_DRAFT.height);
      const normColor = normalizeColorConfig(data.color);
      const normSmoothing = normalizeSmoothingConfig(data.smoothing);
      const normBb = normalizeBlackborderConfig(data.blackborderdetector);
      const normBg = normalizeBackgroundEffectConfig(data.backgroundEffect);

      latestRef.current = {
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
      if (mountedRef.current) {
        setStatusBanner({
          text: `Failed to load Global profile: ${getErrorMessage(e)}`,
          isError: true,
        });
      }
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    void loadMasterSettingsProfile();

    return () => {
      mountedRef.current = false;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      if (dirtyRef.current) {
        void commitMasterSettings(true);
      }
    };
  }, [commitMasterSettings, loadMasterSettingsProfile]);

  /**
   * Copies all settings from another saved profile into `"default"` via the
   * backend, then reloads the form state to reflect the copied values.
   */
  const handleLoadAndApplyFromSource = useCallback(
    async (source: GameProfileSummary) => {
      if (customGameActive) return;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      dirtyRef.current = false;
      setBusy(true);
      try {
        const msg = await applyProfileToGame(
          source.app_id,
          "default",
          "Global profile"
        );
        if (!mountedRef.current) return;
        await loadMasterSettingsProfile();
        if (!mountedRef.current) return;
        setStatusBanner({
          text:
            msg ||
            `Applied ${source.name || source.app_id} to Global profile`,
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
    [customGameActive, loadMasterSettingsProfile]
  );

  const openLoadProfileModal = () => {
    if (customGameActive) return;
    const targetWindow = getModalWindow?.();
    const modalElement = (
      <LoadGameProfileModal
        targetAppId="default"
        targetGameLabel="Global profile"
        onSelectSource={(source) => void handleLoadAndApplyFromSource(source)}
      />
    );
    try {
      showModal(modalElement, targetWindow);
    } catch {
      showModal(modalElement);
    }
  };

  const handleOffToggle = (offSelected: boolean) => {
    if (customGameActive) return;
    const nextEnabled = !offSelected;
    latestRef.current.enabled = nextEnabled;
    setEnabled(nextEnabled);
    scheduleCommit();
  };

  const isHdrSignal = signal === "HDR";

  const handleHdrToggle = (nextHdr: boolean) => {
    if (customGameActive || !isHdrSignal) return;
    latestRef.current.hdr = nextHdr;
    setHdr(nextHdr);
    scheduleCommit();
  };

  const handleCaptureWidthChange = (nextWidth: string) => {
    if (customGameActive) return;
    latestRef.current.captureWidth = nextWidth;
    setCaptureWidth(nextWidth);
    scheduleCommit();
  };

  const handleCaptureHeightChange = (nextHeight: string) => {
    if (customGameActive) return;
    latestRef.current.captureHeight = nextHeight;
    setCaptureHeight(nextHeight);
    scheduleCommit();
  };

  const handleCaptureResolutionCommit = () => {
    if (customGameActive) return;
    if (dirtyRef.current) {
      void commitMasterSettings(false);
    }
  };

  const handleColorChange = (next: HyperhdrColorConfig) => {
    if (customGameActive) return;
    latestRef.current.color = next;
    setColorCfg(next);
    scheduleCommit();
  };

  const handleSmoothingChange = (next: HyperhdrSmoothingConfig) => {
    if (customGameActive) return;
    latestRef.current.smoothing = next;
    setSmoothingCfg(next);
    scheduleCommit();
  };

  const handleBlackborderChange = (next: HyperhdrBlackborderConfig) => {
    if (customGameActive) return;
    latestRef.current.blackborder = next;
    setBlackborderCfg(next);
    scheduleCommit();
  };

  const handleBackgroundEffectChange = (next: EffectValue) => {
    if (customGameActive) return;
    const prevEnabled = latestRef.current.backgroundEffect.enable;
    const updated: HyperhdrBackgroundEffectConfig = {
      enable: next.enable,
      type: next.type,
      effect: next.effect,
      color: next.color,
    };
    latestRef.current.backgroundEffect = updated;
    setBackgroundEffectCfg(updated);
    // Toggling Background Effect on/off pauses or resumes Gamescope capture,
    // so apply it immediately instead of waiting for the 2-second debounce.
    if (prevEnabled !== updated.enable) {
      dirtyRef.current = true;
      void commitMasterSettings(false);
    } else {
      scheduleCommit();
    }
  };

  const isOff = !enabled;

  return (
    <div className="hyperled-master-tab">
      <PanelSection title="Global Profile">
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
            Default profile used when no game is running and for any game
            without its own Custom Game Profile. When you launch a game with a
            Custom Game Profile, its settings take over while you play, and the
            Global Profile is automatically restored when you exit.
          </div>
        </PanelSectionRow>

        {customGameActive ? (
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
              Global profile edits are disabled while a Custom Game Profile exists for{" "}
              <strong>{customGameLabel || "the active game"}</strong>.
            </div>
          </PanelSectionRow>
        ) : (
          <>
            <LoadSavedProfileRow
              description="Copy settings from a saved game profile to Global profile"
              disabled={busy}
              onClick={openLoadProfileModal}
            />
            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <ToggleField
                  label="Off"
                  description="Turn off LED output for Global profile"
                  checked={isOff}
                  onChange={handleOffToggle}
                />
              </div>
            </PanelSectionRow>
          </>
        )}
        {!customGameActive && !isOff && (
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
                            "Enable HyperHDR HDR-to-SDR tone mapping for Global profile.",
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
      </PanelSection>

      {!customGameActive && !isOff && (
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
    </div>
  );
}

