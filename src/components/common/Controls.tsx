/**
 * Shared Steam Deck / gamepad-friendly UI primitives used across the HyperLED
 * settings modal and tab views.
 *
 * These wrappers smooth over Decky UI / SteamOS Big Picture quirks:
 * - `HyperledDropdown` delegates to an in-modal overlay rather than Steam's
 *   portal-based dropdown menu so gamepad focus stays trapped cleanly.
 * - `InlineSliderRow` maps fractional ranges onto integer steps and adds a
 *   single-tap D-pad/arrow fallback so quick taps never get dropped.
 * - `SegmentButton` and `DangerActionButton` provide high-contrast focus states
 *   for controller navigation against the dark modal surface.
 */
import { ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { DialogButton, Focusable, GamepadButton, PanelSectionRow, SliderField } from "@decky/ui";
import { FaChevronDown } from "react-icons/fa";
import { DropdownOverlayContext } from "./OverlayContexts";
import { DropdownOptionEntry } from "../../types";

/**
 * Custom dropdown button that opens `DropdownSelectOverlay` via
 * `DropdownOverlayContext` instead of using Decky's stock `Dropdown`.
 *
 * Stock Decky dropdowns mount in an external Steam portal that can clip inside
 * the centered settings modal or fail to return gamepad focus to the trigger.
 * Capturing the underlying `<button>` element in `triggerEl` lets the parent
 * modal deterministically restore focus when the overlay closes.
 */
export function HyperledDropdown({
  label,
  rgOptions,
  selectedOption,
  disabled = false,
  onChange,
}: {
  label: string;
  rgOptions: DropdownOptionEntry[];
  selectedOption: string;
  disabled?: boolean;
  onChange: (opt: DropdownOptionEntry) => void;
}) {
  const openDropdownPopup = useContext(DropdownOverlayContext);
  const [focused, setFocused] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const selectedEntry = rgOptions.find((o) => o.data === selectedOption);
  const displayLabel = selectedEntry?.label ?? selectedOption;

  const handleOpen = () => {
    if (disabled || !openDropdownPopup) return;
    // Pass the actual button DOM node so HyperledSettingsModal can refocus it
    // once the user selects an option or presses B to cancel.
    const triggerEl = wrapRef.current?.querySelector("button") ?? null;
    openDropdownPopup({
      title: label,
      options: rgOptions,
      selectedOption,
      onSelect: onChange,
      triggerEl,
    });
  };

  return (
    <div
      ref={wrapRef}
      style={{
        display: "flex",
        width: "100%",
        minWidth: "168px",
        maxWidth: "100%",
      }}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={() => setFocused(false)}
    >
      <DialogButton
        className={`hyperled-dropdown-btn${
          focused && !disabled ? " hyperled-focused" : ""
        }`}
        disabled={disabled}
        onClick={handleOpen}
        style={{
          width: "100%",
          minWidth: 0,
          minHeight: "38px",
          height: "auto",
          margin: 0,
          padding: "7px 12px",
          fontSize: "13px",
          fontWeight: focused && !disabled ? 700 : 500,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "10px",
          textAlign: "left",
          backgroundColor: "rgba(255, 255, 255, 0.08)",
          border: "1px solid rgba(255, 255, 255, 0.16)",
          borderRadius: "4px",
          color: "#ffffff",
          boxSizing: "border-box",
        }}
      >
        <span
          style={{
            minWidth: 0,
            flex: 1,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {displayLabel}
        </span>
        <FaChevronDown
          style={{
            flexShrink: 0,
            fontSize: "11px",
            opacity: 0.8,
          }}
        />
      </DialogButton>
    </div>
  );
}

/**
 * Gamepad-friendly inline slider row with a right-aligned numeric readout.
 *
 * Two non-obvious workarounds are built into this component:
 * 1. **Integer step-index mapping**: Decky's `SliderField` is always driven in
 *    integer steps (`0..totalSteps`, `step={1}`) and converted back to the
 *    caller's `[min, max]` range with `decimals` rounding. This avoids
 *    floating-point drift on fine ranges (e.g. `0.0039` backlight steps).
 * 2. **Single-tap D-pad / arrow-key fallback**: On high-step-count sliders,
 *    Steam's `SliderField` can swallow quick left/right taps before its repeat
 *    logic advances the value. We track press start via Steam's virtual gamepad
 *    events (`vgp_onbuttondown` / `vgp_ondirection`) and, if `SliderField` has
 *    not already advanced by `vgp_onbuttonup` / `keyup`, commit a single ±1
 *    step in a microtask.
 */
export function InlineSliderRow({
  label,
  description,
  value,
  min,
  max,
  step,
  decimals = 0,
  disabled = false,
  onChange,
}: {
  label: string;
  description?: string;
  value: number;
  min: number;
  max: number;
  step: number;
  decimals?: number;
  disabled?: boolean;
  onChange: (value: number) => void;
}) {
  const safeStep = step > 0 ? step : 1;
  const totalSteps = Math.max(1, Math.round((max - min) / safeStep));
  const sliderStepIndex = Math.max(
    0,
    Math.min(totalSteps, Math.round((value - min) / safeStep))
  );

  const sliderWrapRef = useRef<HTMLDivElement | null>(null);
  // Tracks the most recent step index across rapid inputs before React re-renders.
  const effectiveStepRef = useRef<number>(sliderStepIndex);
  const prevPropStepRef = useRef<number>(sliderStepIndex);
  // Sync local step tracking when the parent pushes a new value (e.g. profile load).
  if (prevPropStepRef.current !== sliderStepIndex) {
    prevPropStepRef.current = sliderStepIndex;
    effectiveStepRef.current = sliderStepIndex;
  }

  // Mutable snapshot read by the long-lived DOM/gamepad event listeners below
  // so the effect can register once on mount without stale closures.
  const latestRef = useRef({
    value,
    min,
    max,
    safeStep,
    totalSteps,
    decimals,
    disabled,
    onChange,
  });
  latestRef.current = {
    value,
    min,
    max,
    safeStep,
    totalSteps,
    decimals,
    disabled,
    onChange,
  };

  // Tracks an in-progress left/right D-pad or arrow press so button-up can tell
  // whether SliderField already moved or needs a fallback single-step nudge.
  const activePressRef = useRef<{
    button: number;
    dir: -1 | 1;
    startStep: number;
    didAdvance: boolean;
    startedAt: number;
  } | null>(null);

  const handleSliderChange = useCallback((rawStepIdx: number) => {
    const {
      totalSteps: maxIdx,
      min: lo,
      max: hi,
      safeStep: st,
      decimals: dec,
      onChange: cb,
    } = latestRef.current;
    const nextIdx = Math.max(0, Math.min(maxIdx, Math.round(rawStepIdx)));
    const press = activePressRef.current;
    if (press && nextIdx !== press.startStep) {
      press.didAdvance = true;
    }
    effectiveStepRef.current = nextIdx;
    const rawVal = Math.max(lo, Math.min(hi, lo + nextIdx * st));
    const nextVal = dec > 0 ? Number(rawVal.toFixed(dec)) : Math.round(rawVal);
    if (nextVal === latestRef.current.value) {
      return;
    }
    latestRef.current.value = nextVal;
    cb(nextVal);
  }, []);

  useEffect(() => {
    const el = sliderWrapRef.current;
    if (!el) return;
    const doc = el.ownerDocument;

    const onPressStart = (evt: Event) => {
      if (latestRef.current.disabled) return;
      const detail = (
        evt as CustomEvent<{ button?: number; is_repeat?: boolean }>
      ).detail;
      const btn = detail?.button;
      if (btn === GamepadButton.DIR_LEFT || btn === GamepadButton.DIR_RIGHT) {
        if (!detail?.is_repeat) {
          const now = performance.now();
          const existing = activePressRef.current;
          // Both `vgp_onbuttondown` and `vgp_ondirection` can fire for the same
          // press within a frame; ignore the duplicate within 16ms so we keep
          // the original `startStep` and `didAdvance` flag.
          if (!existing || existing.button !== btn || now - existing.startedAt > 16) {
            activePressRef.current = {
              button: btn,
              dir: btn === GamepadButton.DIR_RIGHT ? 1 : -1,
              startStep: effectiveStepRef.current,
              didAdvance: false,
              startedAt: now,
            };
          }
        }
      } else if (typeof btn === "number") {
        activePressRef.current = null;
      }
    };

    /**
     * Deferred via `queueMicrotask` so any synchronous `onChange` emitted by
     * `SliderField` during the same release tick sets `press.didAdvance = true`
     * first, preventing double-stepping.
     */
    const commitSingleStepIfNeeded = (press: {
      button: number;
      dir: -1 | 1;
      startStep: number;
      didAdvance: boolean;
    }) => {
      queueMicrotask(() => {
        if (press.didAdvance || latestRef.current.disabled) return;
        const {
          totalSteps: maxIdx,
          min: lo,
          max: hi,
          safeStep: st,
          decimals: dec,
          onChange: cb,
        } = latestRef.current;
        const nextIdx = Math.max(0, Math.min(maxIdx, press.startStep + press.dir));
        if (nextIdx === press.startStep) return;
        effectiveStepRef.current = nextIdx;
        const rawVal = Math.max(lo, Math.min(hi, lo + nextIdx * st));
        const nextVal = dec > 0 ? Number(rawVal.toFixed(dec)) : Math.round(rawVal);
        if (nextVal === latestRef.current.value) return;
        latestRef.current.value = nextVal;
        cb(nextVal);
      });
    };

    const onButtonUp = (evt: Event) => {
      const press = activePressRef.current;
      if (!press) return;
      const detail = (evt as CustomEvent<{ button?: number }>).detail;
      if (detail?.button !== press.button) return;
      activePressRef.current = null;
      commitSingleStepIfNeeded(press);
    };

    const onKeyUp = (evt: KeyboardEvent) => {
      const press = activePressRef.current;
      if (!press) return;
      const expectedKey =
        press.button === GamepadButton.DIR_RIGHT ? "ArrowRight" : "ArrowLeft";
      if (evt.key !== expectedKey) return;
      activePressRef.current = null;
      commitSingleStepIfNeeded(press);
    };

    const onFocusOut = (evt: FocusEvent) => {
      const nextTarget = evt.relatedTarget as Node | null;
      if (nextTarget && el.contains(nextTarget)) return;
      activePressRef.current = null;
    };

    // Listen in capture phase: press starts on the slider wrapper, while
    // releases are attached to `doc` so moving focus or releasing slightly off
    // the element still clears/commits the active press.
    el.addEventListener("vgp_onbuttondown", onPressStart, true);
    el.addEventListener("vgp_ondirection", onPressStart, true);
    el.addEventListener("focusout", onFocusOut);
    doc.addEventListener("vgp_onbuttonup", onButtonUp, true);
    doc.addEventListener("keyup", onKeyUp, true);

    return () => {
      el.removeEventListener("vgp_onbuttondown", onPressStart, true);
      el.removeEventListener("vgp_ondirection", onPressStart, true);
      el.removeEventListener("focusout", onFocusOut);
      doc.removeEventListener("vgp_onbuttonup", onButtonUp, true);
      doc.removeEventListener("keyup", onKeyUp, true);
    };
  }, []);

  const formattedValue =
    decimals > 0 ? value.toFixed(decimals) : String(Math.round(value));

  return (
    <PanelSectionRow>
      <div
        className="hyperled-inline-slider hyperled-transparent-field"
        style={{
          display: "flex",
          alignItems: "center",
          gap: "12px",
          width: "100%",
          opacity: disabled ? 0.5 : 1,
          pointerEvents: disabled ? "none" : "auto",
        }}
      >
        <div ref={sliderWrapRef} style={{ flex: 1, minWidth: 0 }}>
          <SliderField
            label={label}
            description={description}
            layout="inline"
            value={sliderStepIndex}
            min={0}
            max={totalSteps}
            step={1}
            showValue={false}
            disabled={disabled}
            onChange={handleSliderChange}
          />
        </div>
        <span
          style={{
            minWidth: "48px",
            textAlign: "right",
            fontSize: "13px",
            fontWeight: 600,
            fontVariantNumeric: "tabular-nums",
            color: "rgba(255, 255, 255, 0.9)",
            flexShrink: 0,
            paddingRight: "8px",
          }}
        >
          {formattedValue}
        </span>
      </div>
    </PanelSectionRow>
  );
}

/**
 * Segmented-control button used for the modal's top tab bar and FPS presets.
 * Supports an optional `dataTab` attribute (`data-tab`) so `HyperledSettingsModal`
 * can locate and refocus a specific tab button after closing sub-overlays.
 */
export function SegmentButton({
  selected,
  autoFocus,
  dataTab,
  onClick,
  children,
}: {
  selected: boolean;
  autoFocus?: boolean;
  dataTab?: string;
  onClick: () => void;
  children: ReactNode;
}) {
  const [focused, setFocused] = useState(false);

  const backgroundColor = focused
    ? "#ffffff"
    : selected
    ? "#1a9fff"
    : "rgba(255, 255, 255, 0.06)";

  const color = focused
    ? "#0e141b"
    : selected
    ? "#ffffff"
    : "rgba(255, 255, 255, 0.8)";

  return (
    <Focusable
      autoFocus={autoFocus}
      style={{ flex: 1, minWidth: 0, display: "flex" }}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={() => setFocused(false)}
    >
      <DialogButton
        data-tab={dataTab}
        className="hyperled-segment-btn"
        onClick={onClick}
        style={{
          flex: 1,
          minWidth: 0,
          padding: "7px 6px",
          fontSize: "12px",
          fontWeight: selected || focused ? 700 : 500,
          borderRadius: "4px",
          backgroundColor,
          color,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: "6px",
          outline: focused && selected ? "2px solid #1a9fff" : "none",
          outlineOffset: "-2px",
          boxShadow:
            selected && !focused ? "0 1px 4px rgba(0, 0, 0, 0.35)" : "none",
          transition: "background-color 0.1s ease, color 0.1s ease",
        }}
      >
        {children}
      </DialogButton>
    </Focusable>
  );
}

/**
 * Full-width destructive action button (e.g. removing a custom game profile)
 * with red-tinted resting styling and a high-contrast white focused state for
 * gamepad visibility.
 */
export function DangerActionButton({
  disabled,
  onClick,
  children,
}: {
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  const [focused, setFocused] = useState(false);

  return (
    <Focusable
      style={{ width: "100%", display: "flex" }}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={() => setFocused(false)}
    >
      <DialogButton
        className="hyperled-danger-btn"
        disabled={disabled}
        onClick={onClick}
        style={{
          flex: 1,
          width: "100%",
          minHeight: "40px",
          height: "auto",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: "8px",
          padding: "10px 14px",
          fontSize: "13px",
          lineHeight: 1.25,
          fontWeight: focused ? 700 : 600,
          borderRadius: "4px",
          backgroundColor: focused ? "#ffffff" : "rgba(244, 67, 54, 0.25)",
          color: focused ? "#0e141b" : "#ff8a80",
          border: focused
            ? "2px solid #f44336"
            : "1px solid rgba(244, 67, 54, 0.45)",
          boxShadow: focused ? "0 0 0 2px rgba(244, 67, 54, 0.4)" : "none",
          transition: "background-color 0.1s ease, color 0.1s ease",
        }}
      >
        {children}
      </DialogButton>
    </Focusable>
  );
}

/** Glowing status indicator dot (green when running, red when stopped). */
export function StatusDot({ running }: { running: boolean }) {
  return (
    <span
      style={{
        display: "inline-block",
        width: "9px",
        height: "9px",
        borderRadius: "50%",
        marginRight: "8px",
        flexShrink: 0,
        backgroundColor: running ? "#4caf50" : "#f44336",
        boxShadow: running
          ? "0 0 8px rgba(76, 175, 80, 0.8)"
          : "0 0 6px rgba(244, 67, 54, 0.45)",
      }}
    />
  );
}

