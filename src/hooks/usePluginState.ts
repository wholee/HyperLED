/**
 * Core React hooks for reading the currently running Steam app, loading live
 * HyperHDR effect lists, and managing the debounced plugin configuration draft.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Router } from "@decky/ui";
import { getAvailableEffects, getConfig, getHardwareInfo, setConfig } from "../api";
import { setStatusBanner } from "../components/StatusBanner";
import { AUTO_APPLY_DEBOUNCE_MS, INITIAL_DRAFT, buildEffectDropdownOptions } from "../constants";
import { DraftState, HardwareInfo } from "../types";
import { getErrorMessage, mapConfigToDraft, validateDraft } from "../utils/normalize";

/** Reads the currently active game from Steam's `Router.MainRunningApp`. */
export function getRunningAppInfo(): { appId: string; appName: string } {
  const runningApp = Router.MainRunningApp;
  const appId = runningApp?.appid ? String(runningApp.appid) : "";
  const appName = runningApp?.display_name || "";
  return { appId, appName };
}

/**
 * Polls `Router.MainRunningApp` every 1.5s and returns `{ appId, appName }`.
 * Preserves the previous object reference when unchanged to avoid extra re-renders.
 */
export function useRunningAppInfo(): { appId: string; appName: string } {
  const [runningApp, setRunningApp] = useState<{
    appId: string;
    appName: string;
  }>(() => getRunningAppInfo());

  useEffect(() => {
    const syncRunningApp = () => {
      const next = getRunningAppInfo();
      setRunningApp((prev) =>
        prev.appId === next.appId && prev.appName === next.appName ? prev : next
      );
    };
    syncRunningApp();
    const timer = setInterval(syncRunningApp, 1500);
    return () => clearInterval(timer);
  }, []);

  return runningApp;
}

/**
 * Returns effect dropdown options initialized immediately from the built-in
 * list, then asynchronously merged with live effects reported by HyperHDR.
 */
export function useAvailableEffects(): { data: string; label: string }[] {
  const [options, setOptions] = useState<{ data: string; label: string }[]>(
    () => buildEffectDropdownOptions()
  );

  useEffect(() => {
    let cancelled = false;
    void getAvailableEffects()
      .then((names) => {
        if (cancelled || !Array.isArray(names)) return;
        setOptions(buildEffectDropdownOptions(names));
      })
      .catch(() => {
        // Keep built-in effect list on error
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return options;
}

let cachedHardwareInfo: HardwareInfo | null = null;

/**
 * Queries backend DMI, battery, and DRM connector metadata (`get_hardware_info`),
 * caching the snapshot across QAM and modal mounts to avoid UI layout flicker.
 */
export function useHardwareInfo(): HardwareInfo | null {
  const [hardwareInfo, setHardwareInfo] = useState<HardwareInfo | null>(
    () => cachedHardwareInfo
  );

  useEffect(() => {
    let cancelled = false;
    void getHardwareInfo()
      .then((info) => {
        if (cancelled || !info || typeof info !== "object") return;
        cachedHardwareInfo = info;
        setHardwareInfo(info);
      })
      .catch(() => {
        // Keep fallback defaults if backend hardware query fails
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return hardwareInfo;
}

/**
 * Loads `PluginConfig` into editable `DraftState` and auto-saves changes via
 * debounced or immediate commits, flushing any unsaved edits on unmount.
 *
 * Why all six refs are required together:
 * - `draftRef`: Synchronous mirror of `draft` so rapid sequential `updateDraft`
 *   calls, debounced timer callbacks, and the unmount flush always see the
 *   latest edits without stale React closures or re-creating callbacks.
 * - `dirtyRef`: Tracks whether uncommitted local edits exist; prevents redundant
 *   `commitDraft` runs (e.g., on unmount when nothing changed or after an
 *   immediate save already flushed).
 * - `initializedRef`: Blocks `commitDraft` until `getConfig()` finishes hydrating,
 *   so `INITIAL_DRAFT` defaults can never overwrite the user's persisted config
 *   if a save or unmount occurs before initial load completes.
 * - `mountedRef`: Guards async `getConfig()` / `setConfig()` continuations from
 *   mutating React state or showing status banners after unmount.
 * - `lastSavedRef`: Serialized JSON of the last persisted `PluginConfig` (seeded
 *   at load and updated on each save). Deduplicates no-op writes (e.g., toggling
 *   a field off and back on during the debounce window, or reformatting `"030"`
 *   to `30`) while still clearing any prior validation error banner.
 * - `debounceTimerRef`: Tracks the active auto-apply timer so new edits reset
 *   the debounce window, immediate saves cancel pending timers, and unmount
 *   cancels the timer before flushing synchronously-triggered `commitDraft`.
 */
export function usePluginConfigDraft() {
  const [draft, setDraft] = useState<DraftState>(INITIAL_DRAFT);
  const draftRef = useRef<DraftState>(INITIAL_DRAFT);
  const initializedRef = useRef(false);
  const mountedRef = useRef(true);
  const dirtyRef = useRef(false);
  const lastSavedRef = useRef<string>("");
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  /**
   * Validates and persists `target` to the backend if initialized and dirty.
   * When `isUnmounting` is true, status-banner updates are suppressed so closing
   * the QAM or Settings modal does not flash stale feedback.
   */
  const commitDraft = useCallback(
    async (target: DraftState, isUnmounting = false) => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      if (!initializedRef.current || !dirtyRef.current) return;
      dirtyRef.current = false;

      const result = validateDraft(target);
      if ("error" in result) {
        if (!isUnmounting && mountedRef.current) {
          setStatusBanner({ text: result.error, isError: true });
        }
        return;
      }

      const serialized = JSON.stringify(result.config);
      if (serialized === lastSavedRef.current) {
        // Effective config matches what is already saved; clear any prior
        // validation error without triggering a redundant backend write/restart.
        if (!isUnmounting && mountedRef.current) {
          setStatusBanner((prev) => (prev?.isError ? null : prev));
        }
        return;
      }

      try {
        await setConfig(result.config);
        lastSavedRef.current = serialized;
        if (!isUnmounting && mountedRef.current) {
          setStatusBanner({ text: "Applied", isError: false });
        }
      } catch (e: unknown) {
        const msg = `Failed: ${getErrorMessage(e)}`;
        if (!isUnmounting && mountedRef.current) {
          setStatusBanner({
            text: msg,
            isError: true,
          });
        }
      }
    },
    []
  );

  /**
   * Merges `patch` into the draft and schedules a debounced save (or commits
   * immediately for discrete toggles/selects when `saveImmediately` is true).
   */
  const updateDraft = useCallback(
    (patch: Partial<DraftState>, saveImmediately = false) => {
      const next = { ...draftRef.current, ...patch };
      draftRef.current = next;
      dirtyRef.current = true;
      setDraft(next);
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      if (saveImmediately) {
        void commitDraft(next);
      } else {
        debounceTimerRef.current = setTimeout(() => {
          debounceTimerRef.current = null;
          void commitDraft(draftRef.current);
        }, AUTO_APPLY_DEBOUNCE_MS);
      }
    },
    [commitDraft]
  );

  useEffect(() => {
    mountedRef.current = true;
    async function load() {
      try {
        const cfg = await getConfig();
        if (!mountedRef.current) return;
        const loaded = mapConfigToDraft(cfg);
        const validated = validateDraft(loaded);
        if ("config" in validated) {
          lastSavedRef.current = JSON.stringify(validated.config);
        }
        draftRef.current = loaded;
        dirtyRef.current = false;
        setDraft(loaded);
        initializedRef.current = true;
      } catch (e: unknown) {
        if (mountedRef.current) {
          setStatusBanner({
            text: `Failed to load settings: ${getErrorMessage(e)}`,
            isError: true,
          });
        }
      }
    }
    void load();

    return () => {
      mountedRef.current = false;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      // Flush any pending debounced edits before unmount so closing the panel
      // or modal right after typing does not silently drop changes.
      if (dirtyRef.current) {
        void commitDraft(draftRef.current, true);
      }
    };
  }, [commitDraft]);

  return { draft, draftRef, updateDraft, commitDraft };
}

