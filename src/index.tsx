/**
 * Decky Loader plugin entry point for HyperLED.
 *
 * Registers the QAM panel (`Content`), custom header (`TitleView`), game-lifecycle
 * tracking for automatic per-game profile switching, and update-available toast
 * notifications, plus full teardown in `onDismount`.
 */
import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { Router } from "@decky/ui";
import { FaLightbulb } from "react-icons/fa";
import { consumePendingUpdateToast, onGameStateChanged, showUpdateAvailableToast } from "./api";
import { Content } from "./components/Content";
import { TitleView, clearStatusBanner } from "./components/StatusBanner";
import { getRunningAppInfo } from "./hooks/usePluginState";
import { UpdateToastPayload } from "./types";
import { restoreModalOpenSounds } from "./utils/steamUi";

function resolveAppName(appIdNum: number): string {
  const fromStore = window.appStore?.GetAppOverviewByAppID?.(appIdNum)?.display_name;
  if (fromStore) return fromStore;
  const mainApp = Router.MainRunningApp;
  if (mainApp?.appid === appIdNum && mainApp.display_name) {
    return mainApp.display_name;
  }
  return "";
}

export default definePlugin(() => {
  let disposed = false;
  // Tracks the last appId sent to the backend so duplicate callbacks or
  // fallback polls do not repeatedly trigger profile switches.
  let lastNotifiedAppId: string | null = null;
  // Event-driven set of running apps (appId -> display_name), ordered by most recent start.
  const runningApps = new Map<string, string>();
  let hasLifetimeEvent = false;

  const notifyBackend = (appId: string, appName: string) => {
    if (disposed || appId === lastNotifiedAppId) return;
    lastNotifiedAppId = appId;
    void onGameStateChanged(appId, appName).catch(() => {
      // Only reset if a newer transition has not already superseded this one.
      if (!disposed && lastNotifiedAppId === appId) {
        lastNotifiedAppId = null;
      }
    });
  };

  const syncFromRouter = () => {
    const { appId, appName } = getRunningAppInfo();
    notifyBackend(appId, appName);
  };

  const seedFromRouter = () => {
    // If a lifetime event already fired before initial sync, trust event state.
    if (disposed || hasLifetimeEvent) return;
    const routerApps = Array.isArray(Router.RunningApps) ? Router.RunningApps : [];
    for (const app of routerApps) {
      if (app?.appid) {
        runningApps.set(String(app.appid), app.display_name || "");
      }
    }
    const { appId, appName } = getRunningAppInfo();
    if (appId) {
      // Ensure MainRunningApp is last (active) in insertion order.
      runningApps.delete(appId);
      runningApps.set(appId, appName);
    }
    notifyBackend(appId, appName);
  };

  // Defer initial sync briefly so Steam's Router has time to populate after plugin load.
  const initialSyncTimer = setTimeout(seedFromRouter, 1000);

  const lifetimeReg =
    window.SteamClient?.GameSessions?.RegisterForAppLifetimeNotifications?.(
      (data) => {
        if (disposed || !data?.unAppID) return;
        hasLifetimeEvent = true;
        const appId = String(data.unAppID);

        if (data.bRunning) {
          const appName = resolveAppName(data.unAppID);
          runningApps.delete(appId);
          runningApps.set(appId, appName);
          notifyBackend(appId, appName);
        } else {
          runningApps.delete(appId);
          // Pick the remaining active app (preferring Router.MainRunningApp if still tracked).
          const main = getRunningAppInfo();
          if (main.appId && runningApps.has(main.appId)) {
            notifyBackend(main.appId, runningApps.get(main.appId) || main.appName);
            return;
          }
          let nextAppId = "";
          let nextAppName = "";
          for (const [id, name] of runningApps) {
            nextAppId = id;
            nextAppName = name;
          }
          notifyBackend(nextAppId, nextAppName);
        }
      }
    );

  // Only poll Router.MainRunningApp if SteamClient lifetime events are unavailable.
  const fallbackPollInterval = lifetimeReg ? null : setInterval(syncFromRouter, 3000);

  // Live update notification emitted by the Python backend.
  const handleUpdateToastEvent = (payload: UpdateToastPayload) => {
    showUpdateAvailableToast(payload);
    // Clear the backend's pending-toast slot so it is not replayed on next mount.
    void consumePendingUpdateToast().catch(() => {
      // Ignore clear errors
    });
  };
  addEventListener("hyperled_update_available", handleUpdateToastEvent);

  // Drain any update toast queued by the backend before this frontend mounted.
  const pendingToastTimer = setTimeout(() => {
    void consumePendingUpdateToast()
      .then((payload) => {
        showUpdateAvailableToast(payload);
      })
      .catch(() => {
        // Ignore startup pending toast errors
      });
  }, 1500);

  return {
    name: "HyperLED Plugin",
    titleView: <TitleView />,
    content: <Content />,
    icon: <FaLightbulb />,
    onDismount: () => {
      disposed = true;
      restoreModalOpenSounds();
      clearTimeout(initialSyncTimer);
      if (fallbackPollInterval !== null) {
        clearInterval(fallbackPollInterval);
      }
      clearTimeout(pendingToastTimer);
      removeEventListener("hyperled_update_available", handleUpdateToastEvent);
      lifetimeReg?.unregister?.();
      clearStatusBanner();
    },
  };
});