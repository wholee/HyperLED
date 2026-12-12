/**
 * SteamOS Gaming Mode (`@decky/api` + `@decky/ui`) transport and UI primitives
 * adapter for shared `@hyperled/ui` (`src/core-ui/`) components.
 */
import { useState } from "react";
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
  HyperledPrimitives,
  HyperledTransport,
  RowProps,
  SectionProps,
  SliderProps,
  TextInputProps,
  ToggleProps,
} from "../core-ui";
import { HyperledDropdown, InlineSliderRow } from "../components/common/Controls";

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
};
