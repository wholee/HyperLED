/**
 * SteamOS Gaming Mode (`@decky/api` + `@decky/ui`) transport and UI primitives
 * adapter for shared `@hyperled/ui` (`src/core-ui/`) components.
 */
import { useEffect, useRef, useState } from "react";
import { callable, toaster } from "@decky/api";
import {
  DialogButton,
  Field,
  Focusable,
  PanelSection,
  PanelSectionRow,
  TextField,
  ToggleField,
} from "@decky/ui";
import { FaCheckCircle } from "react-icons/fa";
import {
  ButtonProps,
  DropdownProps,
  FocusGroupProps,
  HyperledPrimitives,
  CaptureSurfaceProps,
  HyperledTransport,
  NumberStepperProps,
  RowProps,
  SectionProps,
  SliderProps,
  TextInputProps,
  ToggleProps,
  TransportNotificationOptions,
} from "../core-ui";
import { HyperledDropdown, InlineSliderRow } from "../components/common/Controls";
import { setStatusBanner } from "../components/StatusBanner";

const rpcCallableCache = new Map<string, (...args: unknown[]) => Promise<unknown>>();

function getCachedCallable(method: string): (...args: unknown[]) => Promise<unknown> {
  let fn = rpcCallableCache.get(method);
  if (!fn) {
    fn = callable<unknown[], unknown>(method);
    rpcCallableCache.set(method, fn);
  }
  return fn;
}

export const deckyTransport: HyperledTransport = {
  async call<T = unknown>(method: string, ...args: unknown[]): Promise<T> {
    const fn = getCachedCallable(method);
    return (await fn(...args)) as T;
  },
  toast(title: string, body: string): void {
    try {
      toaster.toast({
        title,
        body,
        icon: <FaCheckCircle />,
        duration: 4500,
        showToast: true,
      });
    } catch {
      // Ignore toast errors when Steam overlay toaster is unavailable
    }
  },
  notify(text: string, options?: TransportNotificationOptions): void {
    setStatusBanner({
      text,
      isError: Boolean(options?.isError || options?.tone === "error"),
      tone: options?.tone,
      durationMs: options?.durationMs,
    });
  },
  clearNotification(): void {
    setStatusBanner(null);
  },
};

function DeckyActionButton({
  onClick,
  disabled = false,
  variant = "default",
  children,
}: ButtonProps) {
  const [focused, setFocused] = useState(false);

  const isPrimary = variant === "primary";
  const isDanger = variant === "danger";

  const restingBg = isPrimary
    ? "rgba(26, 159, 255, 0.25)"
    : isDanger
      ? "rgba(244, 67, 54, 0.25)"
      : "rgba(255, 255, 255, 0.08)";
  const restingColor = isPrimary
    ? "#bfe3ff"
    : isDanger
      ? "#ff8a80"
      : "#ffffff";
  const restingBorder = isPrimary
    ? "1px solid rgba(26, 159, 255, 0.55)"
    : isDanger
      ? "1px solid rgba(244, 67, 54, 0.45)"
      : "1px solid rgba(255, 255, 255, 0.16)";
  const focusedBorder = isPrimary
    ? "2px solid #1a9fff"
    : isDanger
      ? "2px solid #f44336"
      : "2px solid #ffffff";

  return (
    <Focusable
      style={{ flex: "1 1 140px", minWidth: "120px", display: "flex" }}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={() => setFocused(false)}
    >
      <DialogButton
        className={
          isPrimary
            ? "hyperled-primary-btn"
            : isDanger
              ? "hyperled-danger-btn"
              : "hyperled-action-btn"
        }
        disabled={disabled}
        onClick={onClick}
        style={{
          flex: 1,
          width: "100%",
          minHeight: "38px",
          height: "auto",
          margin: 0,
          padding: "8px 14px",
          fontSize: "13px",
          lineHeight: 1.25,
          fontWeight: focused && !disabled ? 700 : 600,
          borderRadius: "4px",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: "8px",
          backgroundColor: focused && !disabled ? "#ffffff" : restingBg,
          color: focused && !disabled ? "#0e141b" : restingColor,
          border: focused && !disabled ? focusedBorder : restingBorder,
          opacity: disabled ? 0.55 : 1,
          transition: "background-color 0.1s ease, color 0.1s ease",
        }}
      >
        {children}
      </DialogButton>
    </Focusable>
  );
}

// Numeric values of `GamepadButton` from `@decky/ui` (declared as an ambient
// enum, so we avoid relying on a runtime export).
const GP_CANCEL = 2;
const GP_SECONDARY = 3;
const GP_OPTIONS = 4;
const GP_BUMPER_LEFT = 5;
const GP_BUMPER_RIGHT = 6;

function DeckyFocusGroup({
  direction = "row",
  className,
  style,
  children,
}: FocusGroupProps) {
  return (
    <Focusable
      flow-children={direction}
      className={className}
      style={style}
    >
      {children}
    </Focusable>
  );
}

function DeckyStepperButton({
  symbol,
  ariaLabel,
  disabled,
  fullWidth = false,
  onClick,
}: {
  symbol: string;
  ariaLabel: string;
  disabled: boolean;
  fullWidth?: boolean;
  onClick: () => void;
}) {
  const [focused, setFocused] = useState(false);

  return (
    <Focusable
      style={{
        display: "flex",
        width: fullWidth ? "100%" : "32px",
        flexShrink: 0,
      }}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={() => setFocused(false)}
    >
      <DialogButton
        className={`hyperled-action-btn${focused && !disabled ? " hyperled-focused" : ""}`}
        disabled={disabled}
        aria-label={ariaLabel}
        onClick={onClick}
        style={{
          width: fullWidth ? "100%" : "32px",
          minWidth: fullWidth ? "100%" : "32px",
          height: "30px",
          minHeight: "30px",
          margin: 0,
          padding: 0,
          fontSize: "16px",
          fontWeight: 800,
          lineHeight: 1,
          borderRadius: "5px",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          backgroundColor:
            focused && !disabled ? "#ffffff" : "rgba(255, 255, 255, 0.09)",
          color: focused && !disabled ? "#0e141b" : "#ffffff",
          border:
            focused && !disabled
              ? "2px solid #ffffff"
              : "1px solid rgba(255, 255, 255, 0.18)",
          opacity: disabled ? 0.35 : 1,
          transition: "background-color 0.1s ease, color 0.1s ease",
        }}
      >
        {symbol}
      </DialogButton>
    </Focusable>
  );
}

/**
 * Compact gamepad-friendly integer stepper (`−` / numeric input / `+`) used
 * around the 2D LED perimeter preview. Supports ±1 via the buttons, direct
 * numeric entry via Steam's on-screen keyboard, and ±`coarseStep` via L1 / R1.
 */
function DeckyNumberStepper({
  label,
  sublabel,
  value,
  min,
  max,
  step = 1,
  coarseStep = 5,
  orientation = "horizontal",
  disabled = false,
  onChange,
  onFocusChange,
}: NumberStepperProps) {
  const [groupFocused, setGroupFocused] = useState(false);
  const [draft, setDraft] = useState(() => String(value));
  const editingRef = useRef(false);

  useEffect(() => {
    if (!editingRef.current) {
      setDraft(String(value));
    }
  }, [value]);

  const clamp = (n: number) => Math.max(min, Math.min(max, Math.round(n)));

  const applyDelta = (delta: number) => {
    if (disabled) return;
    const next = clamp(value + delta);
    if (next !== value) {
      onChange(next);
    }
    setDraft(String(next));
  };

  const commitDraft = (raw: string) => {
    const trimmed = raw.trim();
    if (trimmed === "") {
      setDraft(String(value));
      return;
    }
    const parsed = Number.parseInt(trimmed, 10);
    if (!Number.isFinite(parsed)) {
      setDraft(String(value));
      return;
    }
    const next = clamp(parsed);
    if (next !== value) {
      onChange(next);
    }
    setDraft(String(next));
  };

  const isVertical = orientation === "vertical";

  const inputEl = (
    <div
      className="hyperled-stepper-input"
      style={{
        width: isVertical ? "100%" : "56px",
        minWidth: isVertical ? "100%" : "56px",
        flexShrink: 0,
      }}
    >
      <TextField
        mustBeNumeric
        disabled={disabled}
        value={draft}
        onFocus={() => {
          editingRef.current = true;
        }}
        onBlur={() => {
          editingRef.current = false;
          commitDraft(draft);
        }}
        onChange={(e) => {
          const nextRaw = e.target.value;
          setDraft(nextRaw);
          if (/^\d+$/.test(nextRaw.trim())) {
            const parsed = Number.parseInt(nextRaw.trim(), 10);
            if (Number.isFinite(parsed)) {
              const clamped = clamp(parsed);
              if (clamped !== value) {
                onChange(clamped);
              }
            }
          }
        }}
        onKeyDown={(e: React.KeyboardEvent<HTMLInputElement>) => {
          if (e.key === "Enter") {
            commitDraft(draft);
            e.currentTarget.blur();
          }
        }}
      />
    </div>
  );

  const decrementBtn = (
    <DeckyStepperButton
      symbol="−"
      ariaLabel={`Decrease ${label}`}
      disabled={disabled || value <= min}
      fullWidth={isVertical}
      onClick={() => applyDelta(-step)}
    />
  );

  const incrementBtn = (
    <DeckyStepperButton
      symbol="+"
      ariaLabel={`Increase ${label}`}
      disabled={disabled || value >= max}
      fullWidth={isVertical}
      onClick={() => applyDelta(step)}
    />
  );

  return (
    <Focusable
      className="hyperled-stepper-card"
      flow-children={isVertical ? "column" : "row"}
      onFocusCapture={() => {
        setGroupFocused(true);
        onFocusChange?.(true);
      }}
      onBlurCapture={(e) => {
        const nextTarget = e.relatedTarget as Node | null;
        if (!e.currentTarget.contains(nextTarget)) {
          setGroupFocused(false);
          onFocusChange?.(false);
        }
      }}
      onButtonDown={(evt) => {
        const btn = evt.detail.button;
        if (btn === GP_BUMPER_LEFT) {
          applyDelta(-coarseStep);
          evt.preventDefault();
          evt.stopPropagation();
        } else if (btn === GP_BUMPER_RIGHT) {
          applyDelta(coarseStep);
          evt.preventDefault();
          evt.stopPropagation();
        }
      }}
      style={{
        display: "flex",
        flexDirection: isVertical ? "column" : "row",
        alignItems: "center",
        justifyContent: "center",
        gap: isVertical ? "6px" : "8px",
        padding: isVertical ? "8px 7px" : "6px 10px",
        borderRadius: "8px",
        width: isVertical ? "78px" : "auto",
        backgroundColor: groupFocused
          ? "rgba(26, 159, 255, 0.14)"
          : "rgba(255, 255, 255, 0.05)",
        border: groupFocused
          ? "1px solid rgba(26, 159, 255, 0.7)"
          : "1px solid rgba(255, 255, 255, 0.14)",
        boxShadow: groupFocused
          ? "0 0 12px rgba(26, 159, 255, 0.22)"
          : "none",
        boxSizing: "border-box",
        opacity: disabled ? 0.5 : 1,
        transition: "background-color 0.12s ease, border-color 0.12s ease",
      }}
    >
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: isVertical ? "center" : "flex-start",
          justifyContent: "center",
          minWidth: isVertical ? 0 : "54px",
          gap: "1px",
        }}
      >
        <span
          style={{
            fontSize: "10.5px",
            fontWeight: 700,
            letterSpacing: "0.06em",
            textTransform: "uppercase",
            color: groupFocused ? "#80d8ff" : "rgba(255, 255, 255, 0.72)",
            lineHeight: 1.15,
            whiteSpace: "nowrap",
          }}
        >
          {label}
        </span>
        {sublabel && (
          <span
            style={{
              fontSize: "9.5px",
              fontWeight: 600,
              color: "rgba(255, 213, 79, 0.85)",
              lineHeight: 1.1,
              whiteSpace: "nowrap",
            }}
          >
            {sublabel}
          </span>
        )}
      </div>

      {isVertical ? (
        <>
          {incrementBtn}
          {inputEl}
          {decrementBtn}
        </>
      ) : (
        <>
          {decrementBtn}
          {inputEl}
          {incrementBtn}
        </>
      )}
    </Focusable>
  );
}

/**
 * Full-size Steam Gaming Mode focus trap for the full-screen LED picker.
 *
 * Uses the same `onMoveUp/Down/Left/Right -> true` boundary trap as the
 * settings modal and in-modal overlays (see `TRAP_FOCUS_NAV_PROPS`): the inner
 * leaf has no siblings, so every D-pad press reaches the container's boundary
 * handler, which moves the LED cursor and consumes the event. B is consumed on
 * every press and reported as down / up so the caller can implement
 * "hold B for 5 seconds to exit".
 */
function DeckyCaptureSurface({
  children,
  onDirection,
  onActivate,
  onSecondary,
  onOptions,
  onBumper,
  onCancelDown,
  onCancelUp,
}: CaptureSurfaceProps) {
  const leafRef = useRef<HTMLDivElement | null>(null);

  // Claim gamepad focus once Steam's nav tree has registered the new nodes.
  useEffect(() => {
    const t = setTimeout(() => {
      leafRef.current?.focus({ preventScroll: true });
    }, 30);
    return () => clearTimeout(t);
  }, []);

  const consume = (evt: Event) => {
    evt.preventDefault();
    evt.stopPropagation();
  };

  const moveProps: Record<string, unknown> = {
    onMoveUp: () => {
      onDirection("up");
      return true;
    },
    onMoveDown: () => {
      onDirection("down");
      return true;
    },
    onMoveLeft: () => {
      onDirection("left");
      return true;
    },
    onMoveRight: () => {
      onDirection("right");
      return true;
    },
  };

  return (
    <Focusable
      flow-children="column"
      {...moveProps}
      style={{ width: "100%", height: "100%" }}
      onButtonDown={(evt) => {
        const btn = evt.detail.button;
        if (btn === GP_CANCEL) {
          if (!evt.detail.is_repeat) onCancelDown();
          consume(evt);
        } else if (onSecondary && btn === GP_SECONDARY) {
          if (!evt.detail.is_repeat) onSecondary();
          consume(evt);
        } else if (onOptions && btn === GP_OPTIONS) {
          if (!evt.detail.is_repeat) onOptions();
          consume(evt);
        } else if (onBumper && (btn === GP_BUMPER_LEFT || btn === GP_BUMPER_RIGHT)) {
          if (!evt.detail.is_repeat) onBumper(btn === GP_BUMPER_LEFT ? -1 : 1);
          consume(evt);
        }
      }}
      onButtonUp={(evt) => {
        if (evt.detail.button === GP_CANCEL) {
          onCancelUp();
          consume(evt);
        }
      }}
      onCancelButton={(evt) => consume(evt)}
      onSecondaryButton={onSecondary ? (evt) => consume(evt) : undefined}
      onOptionsButton={onOptions ? (evt) => consume(evt) : undefined}
      onCancelActionDescription="Hold 5s: Exit"
    >
      <Focusable
        ref={leafRef}
        autoFocus
        noFocusRing
        onActivate={() => onActivate()}
        onOKActionDescription="Blink LED"
        onSecondaryActionDescription={onSecondary ? "Live LEDs" : undefined}
        onOptionsActionDescription={onOptions ? "Live Video" : undefined}
        onCancelButton={(evt) => consume(evt)}
        onSecondaryButton={onSecondary ? (evt) => consume(evt) : undefined}
        onOptionsButton={onOptions ? (evt) => consume(evt) : undefined}
        onBlurCapture={() => onCancelUp()}
        style={{ width: "100%", height: "100%", outline: "none" }}
      >
        {children}
      </Focusable>
    </Focusable>
  );
}

export const deckyPrimitives: HyperledPrimitives = {
  Section: ({ title, children }: SectionProps) => (
    <PanelSection title={title}>{children}</PanelSection>
  ),
  Row: ({ children }: RowProps) => <PanelSectionRow>{children}</PanelSectionRow>,
  Toggle: ({ label, description, checked, disabled, onChange }: ToggleProps) => (
    <div className="hyperled-transparent-field" style={{ width: "100%" }}>
      <ToggleField
        label={label}
        description={description}
        checked={checked}
        disabled={disabled}
        onChange={onChange}
      />
    </div>
  ),
  Slider: ({
    label,
    description,
    value,
    min,
    max,
    step,
    decimals,
    valueSuffix,
    disabled,
    onChange,
  }: SliderProps) => (
    <InlineSliderRow
      label={label}
      description={description}
      value={value}
      min={min}
      max={max}
      step={step}
      decimals={decimals}
      valueSuffix={valueSuffix}
      disabled={disabled}
      onChange={onChange}
    />
  ),
  Dropdown: ({
    label,
    description,
    options,
    selectedOption,
    disabled,
    onChange,
  }: DropdownProps) => (
    <div className="hyperled-transparent-field" style={{ width: "100%" }}>
      <Field label={label} description={description}>
        <HyperledDropdown
          label={label}
          rgOptions={options}
          selectedOption={selectedOption}
          disabled={disabled}
          onChange={onChange}
        />
      </Field>
    </div>
  ),
  TextInput: ({
    label,
    description,
    value,
    placeholder,
    disabled,
    onChange,
  }: TextInputProps) => (
    <div className="hyperled-transparent-field" style={{ width: "100%" }}>
      <Field label={label} description={description}>
        <div style={{ minWidth: "210px", width: "100%" }}>
          <TextField
            value={value}
            placeholder={placeholder}
            disabled={disabled}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={(e: React.KeyboardEvent<HTMLInputElement>) => {
              if (e.key === "Enter") {
                e.currentTarget.blur();
              }
            }}
          />
        </div>
      </Field>
    </div>
  ),
  Button: (props: ButtonProps) => <DeckyActionButton {...props} />,
  NumberStepper: (props: NumberStepperProps) => <DeckyNumberStepper {...props} />,
  FocusGroup: (props: FocusGroupProps) => <DeckyFocusGroup {...props} />,
  CaptureSurface: (props: CaptureSurfaceProps) => <DeckyCaptureSurface {...props} />,
};
