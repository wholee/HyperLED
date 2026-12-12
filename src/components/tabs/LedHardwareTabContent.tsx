/**
 * "LED Hardware" tab inside `HyperledSettingsModal`.
 *
 * Wraps `@hyperled/ui`'s `LedHardwareEditor` with the SteamOS Gaming Mode
 * `@decky/api` + `@decky/ui` adapters so users can discover controllers, run
 * the 2-click RGB byte-order wizard, and build their 2D screen perimeter layout
 * directly with a controller without opening an external Web UI.
 */
import {
  HyperledPrimitivesProvider,
  HyperledTransportProvider,
  LedHardwareEditor,
} from "../../core-ui";
import { deckyPrimitives, deckyTransport } from "../../adapters/deckyAdapter";

export function LedHardwareTabContent({
  onHardwareSaved,
  onFullscreenPickerChange,
}: {
  onHardwareSaved?: () => void;
  onFullscreenPickerChange?: (open: boolean) => void;
}) {
  return (
    <div className="hyperled-master-tab" style={{ paddingTop: "2px" }}>
      <HyperledTransportProvider transport={deckyTransport}>
        <HyperledPrimitivesProvider primitives={deckyPrimitives}>
          <LedHardwareEditor
            onHardwareSaved={onHardwareSaved}
            onFullscreenPickerChange={onFullscreenPickerChange}
          />
        </HyperledPrimitivesProvider>
      </HyperledTransportProvider>
    </div>
  );
}
