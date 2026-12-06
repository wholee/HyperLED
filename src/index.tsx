/**
 * Decky Loader plugin entry point for HyperLED.
 *
 * Registers the QAM panel (`Content`), custom header (`TitleView`), game-lifecycle
 * tracking for automatic per-game profile switching, and update-available toast
 * notifications, plus full teardown in `onDismount`.
 */
import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { FaLightbulb } from "react-icons/fa";
import { consumePendingUpdateToast, onGameStateChanged, showUpdateAvailableToast } from "./api";
import { Content } from "./components/Content";
import { TitleView, clearStatusBanner } from "./components/StatusBanner";
import { getRunningAppInfo } from "./hooks/usePluginState";
import { UpdateToastPayload } from "./types";
import { restoreModalOpenSounds } from "./utils/steamUi";

export default definePlugin(() => {
  // Tracks the last appId successfully sent to the backend so polling and
  // Steam lifetime callbacks do not repeatedly trigger profile switches.
  let lastNotifiedAppId: string | null = null;
  // Steam's `Router.MainRunningApp` can lag several seconds behind a game exit.
  // When `RegisterForAppLifetimeNotifications` reports `bRunning === false`, we
  // suppress that appId for 5 seconds so polls do not re-apply the exited game's profile.
  let recentlyExitedAppId: string | null = null;
  let recentlyExitedUntil = 0;

  const notifyCurrentGame = () => {
    const raw = getRunningAppInfo();
    let { appId, appName } = raw;
    if (recentlyExitedAppId) {
      if (appId === recentlyExitedAppId && Date.now() < recentlyExitedUntil) {
        // Treat the lagging appId as exited until the suppression window expires.
        appId = "";
        appName = "";
      } else if (appId !== recentlyExitedAppId) {
        // Router caught up or switched to a different game; clear suppression early.
        recentlyExitedAppId = null;
      }
    }
    if (appId === lastNotifiedAppId) return;
    lastNotifiedAppId = appId;
    void onGameStateChanged(appId, appName).catch(() => {
      // Reset so the next poll retries if the backend call failed.
      lastNotifiedAppId = null;
    });
  };

  // Defer initial sync briefly so Steam's Router has time to populate after plugin load.
  setTimeout(notifyCurrentGame, 1000);

  // Undocumented Steam Client API for immediate game start/exit events.
  const steamClient = (
    window as unknown as {
      SteamClient?: {
        GameSessions?: {
          RegisterForAppLifetimeNotifications?: (
            cb: (data: { unAppID?: number; bRunning?: boolean }) => void
          ) => { unregister?: () => void };
        };
      };
    }
  ).SteamClient;

  const lifetimeReg =
    steamClient?.GameSessions?.RegisterForAppLifetimeNotifications?.(
      (data) => {
        if (data?.bRunning && data?.unAppID) {
          const startedId = String(data.unAppID);
          if (recentlyExitedAppId === startedId) {
            // Same game was relaunched within the exit suppression window.
            recentlyExitedAppId = null;
          }
          // Pre-emptively mark as notified so the fallback poller does not race
          // with the 300ms delay below.
          lastNotifiedAppId = startedId;
          // Wait briefly for `Router.MainRunningApp.display_name` to become available.
          setTimeout(() => {
            const { appId, appName } = getRunningAppInfo();
            const resolvedName = appId === startedId ? appName : "";
            void onGameStateChanged(startedId, resolvedName).catch(() => {
              lastNotifiedAppId = null;
            });
          }, 300);
        } else {
          if (data?.bRunning === false && data?.unAppID) {
            recentlyExitedAppId = String(data.unAppID);
            recentlyExitedUntil = Date.now() + 5000;
          }
          setTimeout(notifyCurrentGame, 150);
        }
      }
    );

  // Fallback poller in case SteamClient lifetime events are unavailable or miss
  // a transition (e.g. non-Steam apps or Steam UI reloads).
  const gamePollInterval = setInterval(notifyCurrentGame, 3000);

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
      restoreModalOpenSounds();
      clearInterval(gamePollInterval);
      clearTimeout(pendingToastTimer);
      removeEventListener("hyperled_update_available", handleUpdateToastEvent);
      lifetimeReg?.unregister?.();
      clearStatusBanner();
    },
  };
});