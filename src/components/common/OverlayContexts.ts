/**
 * React contexts for opening in-modal overlays hosted by `HyperledSettingsModal`.
 *
 * Instead of using Decky's stock `Dropdown` or nested `showModal` portals—which
 * can break SteamOS gamepad focus trapping, clip against the centered modal, or
 * lose focus on dismissal—child controls request an in-modal overlay through
 * these contexts. The modal renders the overlay above the tab body and restores
 * gamepad focus to the requesting trigger element when the overlay closes.
 */
import { createContext } from "react";
import { ColorMatrixOverlayRequest, DropdownOverlayRequest } from "../../types";

/**
 * Callback context for opening `DropdownSelectOverlay` inside the settings modal.
 * Returns `null` when rendered outside `HyperledSettingsModal`.
 */
export const DropdownOverlayContext = createContext<
  ((req: DropdownOverlayRequest) => void) | null
>(null);

/**
 * Callback context for opening `ColorMatrixOverlay` inside the settings modal.
 * Returns `null` when rendered outside `HyperledSettingsModal`.
 */
export const ColorMatrixOverlayContext = createContext<
  ((req: ColorMatrixOverlayRequest) => void) | null
>(null);
