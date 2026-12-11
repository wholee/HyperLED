/**
 * Steam GamepadUI / Big Picture internal helpers for Decky plugins.
 *
 * Encapsulates Steam-client quirks that `@decky/ui` does not fully abstract:
 * 1. Temporarily suppressing Steam's `ShowModal` / `FailedNav` audio cues when
 *    transitioning from the Quick Access Menu (QAM) into a centered modal.
 * 2. Resolving the visible `SP` / overlay `BrowserWindow` and `MenuStore`
 *    (avoiding Steam's hidden `SharedJSContext` window where plugins execute).
 * 3. Reliably closing side menus before presenting a modal.
 * 4. Nudging scroll containers so gamepad focus rings are not clipped at the bottom.
 */
import {
  ESteamUISound,
  Navigation,
  Patch,
  Router,
  SideMenu,
  callOriginal,
  findModuleExport,
  findSP,
  replacePatch,
} from "@decky/ui";

const SUPPRESSED_OPEN_SOUNDS = new Set<ESteamUISound>([
  ESteamUISound.ShowModal,
  ESteamUISound.CloseSideMenu,
  ESteamUISound.BasicNav,
  ESteamUISound.FailedNav,
]);

let modalSoundRestoreTimer: ReturnType<typeof setTimeout> | null = null;
let modalSoundPatches: Patch[] = [];

/** Immediately restores any patched Steam nav-audio methods and cancels the auto-restore timer. */
export function restoreModalOpenSounds() {
  if (modalSoundRestoreTimer) {
    clearTimeout(modalSoundRestoreTimer);
    modalSoundRestoreTimer = null;
  }
  for (const patch of modalSoundPatches) {
    try {
      patch.unpatch();
    } catch {
      // Ignore already-unpatched or torn-down targets
    }
  }
  modalSoundPatches = [];
}

/**
 * Temporarily silences Steam's modal/side-menu transition sounds for
 * `durationMs` (default 200ms) while opening `HyperledSettingsModal`.
 */
export function suppressModalOpenSounds(durationMs = 200) {
  try {
    if (modalSoundPatches.length === 0) {
      const dispatcher = findModuleExport(
        (e) =>
          typeof e?.PlayNavSound === "function" &&
          typeof e?.RegisterCallbackOnPlaySound === "function"
      );
      const audioStore = Router?.m_GamepadUIAudioStore;
      const filter = (args: unknown[]) =>
        SUPPRESSED_OPEN_SOUNDS.has(args[0] as ESteamUISound)
          ? undefined
          : callOriginal;

      for (const [target, key] of [
        [dispatcher, "PlayNavSound"],
        [audioStore, "PlayNavSound"],
        [audioStore, "PlayNavSoundInternal"],
      ] as const) {
        if (target && typeof target[key] === "function") {
          modalSoundPatches.push(replacePatch(target, key, filter));
        }
      }
    }

    if (modalSoundRestoreTimer) clearTimeout(modalSoundRestoreTimer);
    if (modalSoundPatches.length > 0) {
      modalSoundRestoreTimer = setTimeout(restoreModalOpenSounds, durationMs);
    }
  } catch {
    // Never allow sound suppression failures to block UI actions
  }
}

export interface ModalMenuStoreLike {
  CloseSideMenus?: () => void;
  ClearLastRequestedSideMenu?: () => void;
  OpenSideMenu?: (menu: SideMenu) => void;
  IsAnySideMenuVisible?: () => boolean;
}

interface ModalTarget {
  browserWindow?: Window;
  menuStore?: ModalMenuStoreLike;
}

/**
 * Decky plugins execute inside Steam's hidden `SharedJSContext` window (whose
 * `document.title` is not `"SP"`). Mounting a modal into `SharedJSContext` makes
 * it invisible, so we explicitly filter it out when picking a target window.
 */
function isSharedJsContextWindow(win: Window | undefined): boolean {
  return Boolean(win && win === window && document.title !== "SP");
}

/**
 * Resolves the visible Steam `BrowserWindow` and its `MenuStore` for hosting a
 * centered modal, walking a 3-step fallback chain:
 * 1. Currently focused GamepadUI or in-game overlay window (best when invoked in-game).
 * 2. `Router.WindowStore.GamepadUIMainWindowInstance` (main Big Picture / SteamOS `SP` window).
 * 3. Decky's `findSP()` fallback.
 */
export function resolveModalTarget(): ModalTarget {
  const mainInstance = Router.WindowStore?.GamepadUIMainWindowInstance;

  try {
    const focused = Router.GetFocusedWindowInstance?.();
    const isGamepadOrOverlay = Boolean(
      focused &&
        (focused === mainInstance ||
          focused.IsGamepadUIWindow?.() ||
          focused.IsMainGamepadUIWindow?.() ||
          focused.IsGamepadUIOverlayWindow?.())
    );
    if (
      focused?.BrowserWindow &&
      isGamepadOrOverlay &&
      !isSharedJsContextWindow(focused.BrowserWindow)
    ) {
      return {
        browserWindow: focused.BrowserWindow,
        menuStore: focused.MenuStore,
      };
    }
  } catch {
    // Focus lookup can fail or be unset right after boot; fall back below.
  }

  if (
    mainInstance?.BrowserWindow &&
    !isSharedJsContextWindow(mainInstance.BrowserWindow)
  ) {
    return {
      browserWindow: mainInstance.BrowserWindow,
      menuStore: mainInstance.MenuStore,
    };
  }

  let spWindow: Window | undefined;
  try {
    spWindow = findSP();
  } catch {
    spWindow = undefined;
  }

  return {
    browserWindow:
      spWindow && !isSharedJsContextWindow(spWindow) ? spWindow : undefined,
    menuStore: mainInstance?.MenuStore,
  };
}

/**
 * Closes open Steam side menus (QAM / Steam menu) so they do not overlap or
 * steal gamepad focus from a newly opened centered modal.
 *
 * Tries the target window's `preferredMenuStore` first, also closes the main
 * window's `MenuStore` if it differs and still has a menu open, and falls back
 * to `Navigation.CloseSideMenus()` if neither store handled it.
 */
export function closeAllSideMenus(preferredMenuStore?: ModalMenuStoreLike) {
  let closedViaStore = false;

  const tryClose = (store?: ModalMenuStoreLike) => {
    if (!store?.CloseSideMenus) return;
    try {
      store.CloseSideMenus();
      // Clear Steam's remembered menu request so it does not auto-reopen on focus return.
      store.ClearLastRequestedSideMenu?.();
      closedViaStore = true;
    } catch {
      // Ignore and try fallback
    }
  };

  tryClose(preferredMenuStore);

  const mainMenuStore = Router.WindowStore?.GamepadUIMainWindowInstance
    ?.MenuStore;
  if (mainMenuStore && mainMenuStore !== preferredMenuStore) {
    try {
      if (
        typeof mainMenuStore.IsAnySideMenuVisible !== "function" ||
        mainMenuStore.IsAnySideMenuVisible()
      ) {
        tryClose(mainMenuStore);
      }
    } catch {
      tryClose(mainMenuStore);
    }
  }

  if (!closedViaStore) {
    try {
      Navigation.CloseSideMenus();
    } catch {
      // Ignore
    }
  }
}


/**
 * Ensures focused elements (and their outer selection rings) clear the bottom
 * edge of a scroll container by at least 12px.
 *
 * Uses `scrollEl.ownerDocument.defaultView` for `requestAnimationFrame` because
 * Decky modals render inside the `SP` window rather than `SharedJSContext`.
 */
export function ensureBottomFocusVisible(
  scrollEl: HTMLElement | null,
  target: EventTarget | null,
  wrapperSelector?: string
) {
  if (!scrollEl || !(target instanceof HTMLElement)) return;
  const checkEl =
    (wrapperSelector ? target.closest<HTMLElement>(wrapperSelector) : null) ??
    target;
  const win = scrollEl.ownerDocument?.defaultView ?? window;
  const schedule =
    typeof win.requestAnimationFrame === "function"
      ? win.requestAnimationFrame.bind(win)
      : (cb: FrameRequestCallback) => setTimeout(cb, 0);

  schedule(() => {
    if (!scrollEl.isConnected || !checkEl.isConnected) return;
    const containerRect = scrollEl.getBoundingClientRect();
    const elRect = checkEl.getBoundingClientRect();
    const minBottomClearance = 12;
    const delta = elRect.bottom - (containerRect.bottom - minBottomClearance);
    // Only scroll down if doing so keeps the top of the element inside the viewport.
    if (delta > 0 && elRect.top - delta >= containerRect.top + 8) {
      scrollEl.scrollTop += delta;
    }
  });
}

