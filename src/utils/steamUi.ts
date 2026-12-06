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
import { ESteamUISound, Navigation, Router, SideMenu, findSP } from "@decky/ui";

interface NavAudioStoreLike {
  PlayNavSound?: (type: ESteamUISound) => void;
  PlayNavSoundInternal?: (type: ESteamUISound) => void;
}

type AudioMethodKey = "PlayNavSound" | "PlayNavSoundInternal";

let modalSoundRestoreTimer: ReturnType<typeof setTimeout> | null = null;
let hookedAudioStore: NavAudioStoreLike | null = null;
let restorePlayNavSound: (() => void) | null = null;
let restorePlayNavSoundInternal: (() => void) | null = null;

/**
 * Monkey-patches a single nav-sound method on Steam's audio store and returns
 * a teardown closure that restores the exact prior property descriptor.
 * Handles both non-configurable writable own properties and prototype-inherited
 * / configurable properties cleanly.
 */
function patchAudioMethod(
  store: NavAudioStoreLike,
  key: AudioMethodKey,
  shouldSuppress: (type: ESteamUISound) => boolean
): (() => void) | null {
  try {
    const current = store[key];
    if (typeof current !== "function") return null;

    const orig = current.bind(store);
    const wrapped = (type: ESteamUISound) => {
      if (shouldSuppress(type)) return;
      orig(type);
    };

    const ownDesc = Object.getOwnPropertyDescriptor(store, key);
    if (ownDesc && !ownDesc.configurable) {
      // Cannot redefine via `Object.defineProperty`; fall back to direct assignment
      // only if the property is writable or has a setter.
      if (!ownDesc.writable && !ownDesc.set) {
        return null;
      }
      store[key] = wrapped;
      return () => {
        try {
          store[key] = current;
        } catch {
          // Ignore restore failure on non-configurable property
        }
      };
    }

    Object.defineProperty(store, key, {
      configurable: true,
      enumerable: ownDesc?.enumerable ?? false,
      writable: true,
      value: wrapped,
    });

    return () => {
      try {
        if (ownDesc) {
          Object.defineProperty(store, key, ownDesc);
        } else {
          // Method originally lived on the prototype; delete our shadowing property.
          delete (store as Record<string, unknown>)[key];
        }
      } catch {
        // Ignore restore failure
      }
    };
  } catch {
    return null;
  }
}

/** Immediately restores any patched Steam nav-audio methods and cancels the auto-restore timer. */
export function restoreModalOpenSounds() {
  if (modalSoundRestoreTimer) {
    clearTimeout(modalSoundRestoreTimer);
    modalSoundRestoreTimer = null;
  }
  const restoreMain = restorePlayNavSound;
  const restoreInternal = restorePlayNavSoundInternal;
  hookedAudioStore = null;
  restorePlayNavSound = null;
  restorePlayNavSoundInternal = null;

  restoreMain?.();
  restoreInternal?.();
}

/**
 * Temporarily silences Steam's `ShowModal` and `FailedNav` UI sounds for
 * `durationMs` (default 450ms).
 *
 * Closing the QAM while simultaneously opening a Decky modal often causes Steam
 * to emit a jarring `FailedNav` buzz or double-chime as focus transfers between
 * windows. Patching both `PlayNavSound` and `PlayNavSoundInternal` covers both
 * public and internal Steam call sites, and auto-restores after `durationMs`.
 */
export function suppressModalOpenSounds(durationMs = 450) {
  try {
    const audioStore = (Router?.m_GamepadUIAudioStore ??
      (
        window as unknown as {
          SteamUIStore?: { m_GamepadUIAudioStore?: NavAudioStoreLike };
        }
      ).SteamUIStore?.m_GamepadUIAudioStore) as NavAudioStoreLike | undefined;
    if (!audioStore) return;

    // If Steam recreated its audio store instance, restore the previous one first.
    if (hookedAudioStore && hookedAudioStore !== audioStore) {
      restoreModalOpenSounds();
    }

    const shouldSuppress = (type: ESteamUISound) =>
      type === ESteamUISound.ShowModal || type === ESteamUISound.FailedNav;

    hookedAudioStore = audioStore;

    if (!restorePlayNavSound) {
      restorePlayNavSound = patchAudioMethod(
        audioStore,
        "PlayNavSound",
        shouldSuppress
      );
    }

    if (!restorePlayNavSoundInternal) {
      restorePlayNavSoundInternal = patchAudioMethod(
        audioStore,
        "PlayNavSoundInternal",
        shouldSuppress
      );
    }

    if (modalSoundRestoreTimer) {
      clearTimeout(modalSoundRestoreTimer);
    }
    if (restorePlayNavSound || restorePlayNavSoundInternal) {
      modalSoundRestoreTimer = setTimeout(restoreModalOpenSounds, durationMs);
    } else {
      hookedAudioStore = null;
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

function getSteamWindowStore() {
  return (
    Router.WindowStore ??
    (Router as unknown as { m_WindowStore?: typeof Router.WindowStore })
      .m_WindowStore
  );
}

/**
 * Resolves the visible Steam `BrowserWindow` and its `MenuStore` for hosting a
 * centered modal, walking a priority fallback chain:
 * 1. Currently focused GamepadUI or in-game overlay window (best when invoked in-game).
 * 2. `GamepadUIMainWindowInstance` (main Big Picture / SteamOS `SP` window).
 * 3. Any GamepadUI/overlay window in `SteamUIWindows`.
 * 4. Any non-`SharedJSContext` window in `SteamUIWindows`.
 * 5. Decky's `findSP()` fallback.
 */
export function resolveModalTarget(): ModalTarget {
  const windowStore = getSteamWindowStore();
  const mainInstance = windowStore?.GamepadUIMainWindowInstance;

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

  const gamepadWindow = windowStore?.SteamUIWindows?.find(
    (w) =>
      Boolean(w?.BrowserWindow) &&
      !isSharedJsContextWindow(w.BrowserWindow) &&
      (w.IsGamepadUIWindow?.() ||
        w.IsMainGamepadUIWindow?.() ||
        w.IsGamepadUIOverlayWindow?.())
  );
  if (gamepadWindow?.BrowserWindow) {
    return {
      browserWindow: gamepadWindow.BrowserWindow,
      menuStore: gamepadWindow.MenuStore,
    };
  }

  const firstWindow = windowStore?.SteamUIWindows?.find(
    (w) =>
      Boolean(w?.BrowserWindow) &&
      !isSharedJsContextWindow(w.BrowserWindow)
  );
  if (firstWindow?.BrowserWindow) {
    return {
      browserWindow: firstWindow.BrowserWindow,
      menuStore: firstWindow.MenuStore,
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
    menuStore: mainInstance?.MenuStore ?? firstWindow?.MenuStore,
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

  const mainMenuStore = getSteamWindowStore()?.GamepadUIMainWindowInstance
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

