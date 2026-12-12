/**
 * In-modal stacked overlays rendered directly inside `HyperledSettingsModal`.
 *
 * Rendering these popups as positioned layers inside the main settings modal
 * (rather than opening nested Decky `showModal` portals) keeps SteamOS gamepad
 * focus trapping, B-button (`onCancelButton`) dismissal, and focus restoration
 * to the originating trigger control predictable and glitch-free.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { DialogButton, Field, Focusable, Navigation, ToggleField } from "@decky/ui";
import { FaCheck, FaExternalLinkAlt } from "react-icons/fa";
import { StatusBannerBadge, useStatusBanner } from "../StatusBanner";
import { RgbCalibrationMatrix } from "../editor/RgbCalibrationMatrix";
import { POPUP_BACKDROP_STYLE, TRAP_FOCUS_NAV_PROPS } from "../../constants";
import { ColorMatrixOverlayRequest, ColorMatrixValues, DropdownOptionEntry, DropdownOverlayRequest, HyperhdrWebUiInfo, RgbTuple } from "../../types";
import { ensureBottomFocusVisible } from "../../utils/steamUi";

/** Single selectable option row inside `DropdownSelectOverlay`. */
function DropdownOptionRow({
  option,
  selected,
  onSelect,
}: {
  option: DropdownOptionEntry;
  selected: boolean;
  onSelect: () => void;
}) {
  const [focused, setFocused] = useState(false);

  return (
    <Focusable
      autoFocus={selected}
      style={{ display: "flex", width: "100%" }}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={() => setFocused(false)}
    >
      <DialogButton
        data-selected={selected ? "true" : "false"}
        className={`hyperled-dropdown-option${focused ? " hyperled-focused" : ""}`}
        onClick={onSelect}
        style={{
          width: "100%",
          minHeight: "38px",
          height: "auto",
          margin: 0,
          padding: "8px 12px",
          fontSize: "13px",
          lineHeight: 1.35,
          fontWeight: selected || focused ? 700 : 500,
          textAlign: "left",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "10px",
          whiteSpace: "normal",
          backgroundColor: selected
            ? "rgba(26, 159, 255, 0.22)"
            : "rgba(255, 255, 255, 0.06)",
          border: selected
            ? "1px solid rgba(26, 159, 255, 0.65)"
            : "1px solid rgba(255, 255, 255, 0.1)",
          color: "#ffffff",
          borderRadius: "6px",
          boxSizing: "border-box",
        }}
      >
        <span style={{ flex: 1, minWidth: 0 }}>{option.label}</span>
        {selected && (
          <FaCheck
            style={{
              flexShrink: 0,
              fontSize: "12px",
              color: "#74c0fc",
            }}
          />
        )}
      </DialogButton>
    </Focusable>
  );
}

/**
 * In-modal replacement for Decky's stock dropdown menu.
 * Traps directional gamepad navigation within the option list, auto-focuses the
 * currently selected option after mount, and closes on selection, backdrop
 * click, or B/Cancel press.
 */
export function DropdownSelectOverlay({
  request,
  onClose,
}: {
  request: DropdownOverlayRequest;
  onClose: () => void;
}) {
  const listRef = useRef<HTMLDivElement | null>(null);

  // Delay initial focus slightly so Steam's gamepad navigation tree finishes
  // registering the newly mounted Focusable rows before we focus & scroll.
  useEffect(() => {
    const t = setTimeout(() => {
      const listEl = listRef.current;
      if (!listEl) return;
      const targetBtn =
        listEl.querySelector<HTMLButtonElement>('button[data-selected="true"]') ??
        listEl.querySelector<HTMLButtonElement>("button");
      if (targetBtn) {
        targetBtn.focus();
        targetBtn.scrollIntoView({ block: "nearest" });
      }
    }, 25);
    return () => clearTimeout(t);
  }, []);

  return (
    <div
      style={POPUP_BACKDROP_STYLE}
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <Focusable
        flow-children="column"
        onCancelButton={onClose}
        {...TRAP_FOCUS_NAV_PROPS}
        style={{
          width: "min(480px, 92%)",
          maxHeight: "82%",
          display: "flex",
          flexDirection: "column",
          backgroundColor: "#0e141b",
          borderRadius: "10px",
          border: "1px solid rgba(255, 255, 255, 0.2)",
          boxShadow: "0 16px 40px rgba(0, 0, 0, 0.85)",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            padding: "12px 16px",
            borderBottom: "1px solid rgba(255, 255, 255, 0.1)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "12px",
            flexShrink: 0,
          }}
        >
          <span
            style={{
              fontSize: "15px",
              fontWeight: 700,
              color: "#ffffff",
              minWidth: 0,
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {request.title}
          </span>
          <DialogButton
            onClick={onClose}
            style={{
              minWidth: "auto",
              width: "auto",
              padding: "4px 12px",
              fontSize: "12px",
              margin: 0,
              flexShrink: 0,
            }}
          >
            Close
          </DialogButton>
        </div>

        <div
          ref={listRef}
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: "auto",
            padding: "10px 12px",
            display: "flex",
            flexDirection: "column",
            gap: "6px",
          }}
        >
          {request.options.map((opt) => (
            <DropdownOptionRow
              key={opt.data}
              option={opt}
              selected={opt.data === request.selectedOption}
              onSelect={() => {
                request.onSelect(opt);
                onClose();
              }}
            />
          ))}
        </div>
      </Focusable>
    </div>
  );
}

/* =========================================================
- In-Modal Color Calibration Matrix Overlay
- ========================================================= */

function PopupFooterButton({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  const [focused, setFocused] = useState(false);

  return (
    <div
      style={{ display: "flex" }}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={() => setFocused(false)}
    >
      <DialogButton
        className={`hyperled-action-btn${focused ? " hyperled-focused" : ""}`}
        onClick={onClick}
        style={{
          minWidth: "96px",
          width: "auto",
          margin: 0,
          padding: "8px 16px",
          fontSize: "13px",
          fontWeight: focused ? 700 : 600,
          backgroundColor: "rgba(255, 255, 255, 0.08)",
          border: "1px solid rgba(255, 255, 255, 0.16)",
          color: "#ffffff",
        }}
      >
        {label}
      </DialogButton>
    </div>
  );
}

/**
 * In-modal popup hosting `RgbCalibrationMatrix` for editing HyperHDR's 8-row
 * primary/secondary/white/black RGB calibration table.
 *
 * Maintains a cloned local copy of `initialValues` so inputs update immediately
 * without mutating parent tuples, while forwarding every change to
 * `request.onChange` so the owning tab's 2-second auto-apply debounce persists
 * and applies edits live.
 */
export function ColorMatrixOverlay({
  request,
  onClose,
}: {
  request: ColorMatrixOverlayRequest;
  onClose: () => void;
}) {
  const status = useStatusBanner();
  const [values, setValues] = useState<ColorMatrixValues>(() => ({
    red: [...request.initialValues.red] as RgbTuple,
    green: [...request.initialValues.green] as RgbTuple,
    blue: [...request.initialValues.blue] as RgbTuple,
    cyan: [...request.initialValues.cyan] as RgbTuple,
    magenta: [...request.initialValues.magenta] as RgbTuple,
    yellow: [...request.initialValues.yellow] as RgbTuple,
    white: [...request.initialValues.white] as RgbTuple,
    black: [...request.initialValues.black] as RgbTuple,
  }));
  const cardRef = useRef<HTMLDivElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const footerRef = useRef<HTMLDivElement | null>(null);

  // Move gamepad focus into the overlay once mounted if focus stayed behind on
  // the underlying settings tab.
  useEffect(() => {
    const t = setTimeout(() => {
      const cardEl = cardRef.current;
      const doc = cardEl?.ownerDocument;
      if (!cardEl || !doc) return;
      if (!cardEl.contains(doc.activeElement)) {
        const firstTarget =
          cardEl.querySelector<HTMLElement>("input") ??
          footerRef.current?.querySelector<HTMLElement>("button");
        firstTarget?.focus();
      }
    }, 25);
    return () => clearTimeout(t);
  }, []);

  const handleMatrixChange = (next: ColorMatrixValues) => {
    setValues(next);
    request.onChange(next);
  };

  return (
    <div
      ref={cardRef}
      style={POPUP_BACKDROP_STYLE}
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <Focusable
        className="hyperled-color-matrix-popup"
        flow-children="column"
        onCancelButton={onClose}
        {...TRAP_FOCUS_NAV_PROPS}
        style={{
          width: "min(540px, 94%)",
          maxHeight: "88%",
          display: "flex",
          flexDirection: "column",
          backgroundColor: "#0e141b",
          borderRadius: "10px",
          border: "1px solid rgba(255, 255, 255, 0.2)",
          boxShadow: "0 16px 40px rgba(0, 0, 0, 0.85)",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            padding: "12px 16px",
            borderBottom: "1px solid rgba(255, 255, 255, 0.1)",
            flexShrink: 0,
            display: "flex",
            flexDirection: "column",
            gap: "4px",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "10px",
              minWidth: 0,
            }}
          >
            <div
              style={{
                fontSize: "15px",
                fontWeight: 700,
                color: "#ffffff",
              }}
            >
              Color Calibration Matrix
            </div>
            {status && <StatusBannerBadge status={status} />}
          </div>
          <div
            style={{
              fontSize: "11px",
              opacity: 0.72,
              lineHeight: 1.35,
            }}
          >
            {request.classicConfig
              ? "3-color matrix (Infinite Color Engine off): maps primary Red, Green, and Blue channels to output RGB values."
              : "8-color matrix (Infinite Color Engine on): maps primary, secondary, white, and black channels to output RGB values."}
          </div>
        </div>

        <div
          ref={scrollRef}
          onFocusCapture={(e) =>
            ensureBottomFocusVisible(scrollRef.current, e.target)
          }
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: "auto",
            scrollPaddingTop: "12px",
            scrollPaddingBottom: "16px",
            padding: "12px 16px 20px 16px",
          }}
        >
          <RgbCalibrationMatrix
            values={values}
            classicConfig={Boolean(request.classicConfig)}
            onChange={handleMatrixChange}
          />
        </div>

        <div ref={footerRef}>
          <Focusable
            style={{
              display: "flex",
              justifyContent: "flex-end",
              alignItems: "center",
              padding: "12px 16px",
              borderTop: "1px solid rgba(255, 255, 255, 0.1)",
              flexShrink: 0,
            }}
          >
            <PopupFooterButton label="Back" onClick={onClose} />
          </Focusable>
        </div>
      </Focusable>
    </div>
  );
}

/* =========================================================
- In-Modal Advanced / Hidden Options Overlay (Wizard-style)
- ========================================================= */

/**
 * Hidden "Advanced Options" overlay unlocked by clicking the Settings tab
 * 5 times within 3 seconds. Exposes opt-in power-user toggles (per-profile
 * capture resolution, per-profile HDR toggle, Always Send Bridge Data) and a
 * shortcut to open the local HyperHDR Web UI in Steam's built-in browser.
 */
export function AdvancedOptionsOverlay({
  perProfileCaptureResolution,
  showHdrOption,
  autoHdr,
  showAlwaysSendBridgeData,
  onChangePerProfileCaptureResolution,
  onChangeShowHdrOption,
  onChangeAutoHdr,
  onChangeShowAlwaysSendBridgeData,
  webUiInfo,
  onCloseModal,
  onClose,
}: {
  perProfileCaptureResolution: boolean;
  showHdrOption: boolean;
  autoHdr: boolean;
  showAlwaysSendBridgeData: boolean;
  onChangePerProfileCaptureResolution: (enabled: boolean) => void;
  onChangeShowHdrOption: (enabled: boolean) => void;
  onChangeAutoHdr: (enabled: boolean) => void;
  onChangeShowAlwaysSendBridgeData: (enabled: boolean) => void;
  webUiInfo: HyperhdrWebUiInfo | null;
  onCloseModal?: () => void;
  onClose: () => void;
}) {
  const cardRef = useRef<HTMLDivElement | null>(null);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const initialFocusElRef = useRef<HTMLElement | null>(null);
  const initialFocusDoneRef = useRef(false);
  // Absorb stray mashed presses right after opening (5-click Settings trigger).
  // Each absorbed press extends the guard window; moving gamepad focus away
  // from the initially focused control clears the guard immediately.
  const MASH_GUARD_MS = 500;
  const ignoreActionsUntilRef = useRef<number>(Date.now() + MASH_GUARD_MS);

  const isGuardedAction = useCallback(() => {
    const now = Date.now();
    if (now < ignoreActionsUntilRef.current) {
      ignoreActionsUntilRef.current = now + MASH_GUARD_MS;
      return true;
    }
    return false;
  }, []);

  const clearMashGuard = useCallback(() => {
    ignoreActionsUntilRef.current = 0;
  }, []);

  const hyperhdrWebUiUrl = `http://127.0.0.1:${webUiInfo?.http_port ?? 8090}`;

  /**
   * Dismisses the overlay, main settings modal, and any open Steam side menus
   * before navigating to the local HyperHDR Web UI after a brief delay so
   * Steam's built-in browser opens cleanly in the foreground.
   */
  const handleOpenHyperhdrWebUi = () => {
    if (isGuardedAction()) return;
    onClose();
    onCloseModal?.();
    try {
      Navigation.CloseSideMenus();
    } catch {
      // Ignore if side menus are already closed
    }
    setTimeout(() => {
      try {
        Navigation.NavigateToExternalWeb(hyperhdrWebUiUrl);
      } catch {
        window.open(hyperhdrWebUiUrl, "_blank");
      }
    }, 50);
  };

  useEffect(() => {
    const t = setTimeout(() => {
      const cardEl = cardRef.current;
      const doc = cardEl?.ownerDocument;
      if (!cardEl || !doc) return;
      if (!cardEl.contains(doc.activeElement)) {
        const firstControl =
          bodyRef.current?.querySelector<HTMLElement>(
            'button, [role="switch"], [tabindex]'
          ) ?? cardEl.querySelector<HTMLElement>("button");
        initialFocusElRef.current = firstControl ?? null;
        firstControl?.focus();
      } else {
        initialFocusElRef.current = doc.activeElement as HTMLElement | null;
      }
      initialFocusDoneRef.current = true;
    }, 25);
    return () => clearTimeout(t);
  }, []);

  return (
    <div
      ref={cardRef}
      style={POPUP_BACKDROP_STYLE}
      onFocusCapture={(e) => {
        // Intentional navigation to a different control proves the user is done
        // mashing the Settings tab, so unlock actions right away.
        if (
          initialFocusDoneRef.current &&
          e.target !== initialFocusElRef.current
        ) {
          clearMashGuard();
        }
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          e.stopPropagation();
          if (isGuardedAction()) return;
          onClose();
        }
      }}
    >
      <Focusable
        flow-children="column"
        onCancelButton={onClose}
        {...TRAP_FOCUS_NAV_PROPS}
        style={{
          width: "min(560px, 92%)",
          maxHeight: "86%",
          backgroundColor: "#141820",
          border: "1px solid rgba(255, 255, 255, 0.14)",
          borderRadius: "10px",
          padding: "18px 20px",
          boxShadow: "0 16px 40px rgba(0, 0, 0, 0.6)",
          display: "flex",
          flexDirection: "column",
          gap: "14px",
          color: "#ffffff",
          overflow: "hidden",
          boxSizing: "border-box",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "12px",
            borderBottom: "1px solid rgba(255, 255, 255, 0.1)",
            paddingBottom: "10px",
            flexShrink: 0,
          }}
        >
          <div>
            <div style={{ fontSize: "16px", fontWeight: 700 }}>
              Advanced Options
            </div>
            <div style={{ fontSize: "12px", opacity: 0.7 }}>
              Toggle visibility of hidden options on the main settings tabs
            </div>
          </div>
          <DialogButton
            onClick={() => {
              if (isGuardedAction()) return;
              onClose();
            }}
            style={{
              minWidth: "auto",
              width: "auto",
              padding: "4px 12px",
              fontSize: "12px",
              margin: 0,
            }}
          >
            Close
          </DialogButton>
        </div>

        <div
          ref={bodyRef}
          style={{
            display: "flex",
            flexDirection: "column",
            gap: "8px",
            overflowY: "auto",
            minHeight: 0,
            padding: "6px",
            margin: "-6px",
            boxSizing: "border-box",
          }}
        >
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Enable per profile capture resolution"
              description="Configure Capture Resolution separately for Global and Custom Game profiles"
              checked={perProfileCaptureResolution}
              onChange={(v) => {
                if (isGuardedAction()) return;
                onChangePerProfileCaptureResolution(v);
              }}
            />
          </div>

          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Automatic HDR detection & tone mapping"
              description="Detect 10-bit PQ/HLG HDR from capture bridge and automatically toggle HDR-to-SDR tone mapping"
              checked={autoHdr}
              onChange={(v) => {
                if (isGuardedAction()) return;
                onChangeAutoHdr(v);
              }}
            />
          </div>

          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Enable per profile HDR enable/disable button"
              description="Show the HDR toggle in Global and Custom Game profiles"
              checked={showHdrOption}
              onChange={(v) => {
                if (isGuardedAction()) return;
                onChangeShowHdrOption(v);
              }}
            />
          </div>

          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              label="Enable Always Send Bridge Data button"
              description="Show the Always Send Bridge Data toggle in the Settings tab"
              checked={showAlwaysSendBridgeData}
              onChange={(v) => {
                if (isGuardedAction()) return;
                onChangeShowAlwaysSendBridgeData(v);
              }}
            />
          </div>

          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <Field
              label="Open HyperHDR Web UI"
              description={`Open ${hyperhdrWebUiUrl} in Steam's built-in browser`}
            >
              <DialogButton
                onClick={handleOpenHyperhdrWebUi}
                style={{
                  minWidth: "148px",
                  width: "auto",
                  height: "36px",
                  margin: 0,
                  padding: "0 14px",
                  fontSize: "13px",
                  fontWeight: 600,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: "6px",
                }}
              >
                <FaExternalLinkAlt />
                <span>Open Web UI</span>
              </DialogButton>
            </Field>
          </div>
        </div>
      </Focusable>
    </div>
  );
}

