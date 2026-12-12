/**
 * Shared Steam Deck / gamepad-friendly UI primitives used across the HyperLED
 * settings modal and tab views.
 *
 * These wrappers smooth over Decky UI / SteamOS Big Picture quirks:
 * - `HyperledDropdown` delegates to an in-modal overlay rather than Steam's
 *   portal-based dropdown menu so gamepad focus stays trapped cleanly.
 * - `InlineSliderRow` maps fractional ranges onto integer steps with
 *   `validValues="steps"` to avoid floating-point drift on fine ranges.
 * - `SegmentButton` and `DangerActionButton` provide high-contrast focus states
 *   for controller navigation against the dark modal surface.
 */
import { ReactNode, useCallback, useContext, useRef, useState } from "react";
import { DialogButton, Focusable, PanelSectionRow, SliderField } from "@decky/ui";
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
 * Drives Decky's `SliderField` in integer steps (`0..totalSteps`, `step={1}`,
 * `validValues="steps"`) and converts back to the caller's `[min, max]` range
 * with `decimals` rounding to avoid floating-point drift on fractional steps
 * (e.g. `0.01` / `0.05` color settings).
 */
export function InlineSliderRow({
  label,
  description,
  value,
  min,
  max,
  step,
  decimals = 0,
  valueSuffix = "",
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
  valueSuffix?: string;
  disabled?: boolean;
  onChange: (value: number) => void;
}) {
  const safeStep = step > 0 ? step : 1;
  const totalSteps = Math.max(1, Math.round((max - min) / safeStep));
  const sliderStepIndex = Math.max(
    0,
    Math.min(totalSteps, Math.round((value - min) / safeStep))
  );

  const handleSliderChange = useCallback(
    (rawStepIdx: number) => {
      const nextIdx = Math.max(0, Math.min(totalSteps, Math.round(rawStepIdx)));
      const rawVal = Math.max(min, Math.min(max, min + nextIdx * safeStep));
      const nextVal =
        decimals > 0 ? Number(rawVal.toFixed(decimals)) : Math.round(rawVal);
      if (nextVal === value) {
        return;
      }
      onChange(nextVal);
    },
    [decimals, max, min, onChange, safeStep, totalSteps, value]
  );

  const formattedValue = `${
    decimals > 0 ? value.toFixed(decimals) : String(Math.round(value))
  }${valueSuffix}`;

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
        <div style={{ flex: 1, minWidth: 0 }}>
          <SliderField
            label={label}
            description={description}
            layout="inline"
            value={sliderStepIndex}
            min={0}
            max={totalSteps}
            step={1}
            validValues="steps"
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
 * Full-width primary action button (e.g. creating a custom game profile)
 * with blue-tinted resting styling and a high-contrast white focused state for
 * gamepad visibility.
 */
export function PrimaryActionButton({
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
        className="hyperled-primary-btn"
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
          fontWeight: focused && !disabled ? 700 : 600,
          borderRadius: "4px",
          backgroundColor:
            focused && !disabled ? "#ffffff" : "rgba(26, 159, 255, 0.25)",
          color: focused && !disabled ? "#0e141b" : "#bfe3ff",
          border:
            focused && !disabled
              ? "2px solid #1a9fff"
              : "1px solid rgba(26, 159, 255, 0.55)",
          boxShadow:
            focused && !disabled ? "0 0 0 2px rgba(26, 159, 255, 0.4)" : "none",
          opacity: disabled ? 0.6 : 1,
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

