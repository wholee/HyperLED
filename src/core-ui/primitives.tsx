/**
 * Platform-agnostic UI widget primitives adapter for `@hyperled/ui`.
 *
 * Allows shared feature tabs (such as `LedHardwareEditor`) to render with native
 * `@decky/ui` gamepad-navigable controls inside SteamOS Gaming Mode and clean
 * responsive HTML/CSS widgets inside the standalone/Desktop Mode Web UI.
 */
import { CSSProperties, ReactElement, ReactNode, createContext, useContext } from "react";
import { UiOptionEntry } from "./types";

export interface SectionProps {
  title?: string;
  children: ReactNode;
}

export interface RowProps {
  children: ReactNode;
}

export interface ToggleProps {
  label: string;
  description?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}

export interface SliderProps {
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
}

export interface DropdownProps {
  label: string;
  description?: string;
  options: UiOptionEntry[];
  selectedOption: string;
  disabled?: boolean;
  onChange: (option: UiOptionEntry) => void;
}

export interface TextInputProps {
  label: string;
  description?: string;
  value: string;
  placeholder?: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}

export interface ButtonProps {
  onClick: () => void;
  disabled?: boolean;
  variant?: "default" | "primary" | "danger";
  children: ReactNode;
}

export interface NumberStepperProps {
  label: string;
  sublabel?: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  coarseStep?: number;
  orientation?: "horizontal" | "vertical";
  disabled?: boolean;
  onChange: (value: number) => void;
  onFocusChange?: (focused: boolean) => void;
}

export interface FocusGroupProps {
  direction?: "row" | "column";
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
}

export type NavDirection = "up" | "down" | "left" | "right";

/**
 * A full-size surface that grabs focus on mount and consumes *all* controller /
 * keyboard input (D-pad, A/OK, B/Cancel, bumpers) so nothing can leak to the
 * page behind it. Used by the full-screen LED picker. Exiting is the caller's
 * job (e.g. "hold B for 5 seconds"), driven by `onCancelDown` / `onCancelUp`.
 */
export interface CaptureSurfaceProps {
  children: ReactNode;
  onDirection: (dir: NavDirection) => void;
  onActivate: () => void;
  /** X button (or 'x' key). */
  onSecondary?: () => void;
  /** Y button (or 'y' key). */
  onOptions?: () => void;
  /** L1 / R1 (or PageUp / PageDown). */
  onBumper?: (delta: -1 | 1) => void;
  /** B / Escape pressed (fired once per press, not on auto-repeat). */
  onCancelDown: () => void;
  /** B / Escape released, or focus lost. */
  onCancelUp: () => void;
}

export interface HyperledPrimitives {
  Section: (props: SectionProps) => ReactElement | null;
  Row: (props: RowProps) => ReactElement | null;
  Toggle: (props: ToggleProps) => ReactElement | null;
  Slider: (props: SliderProps) => ReactElement | null;
  Dropdown: (props: DropdownProps) => ReactElement | null;
  TextInput: (props: TextInputProps) => ReactElement | null;
  Button: (props: ButtonProps) => ReactElement | null;
  /** Optional; shared widgets fall back to a standard HTML number stepper. */
  NumberStepper?: (props: NumberStepperProps) => ReactElement | null;
  /** Optional; shared widgets fall back to a plain `<div>` container. */
  FocusGroup?: (props: FocusGroupProps) => ReactElement | null;
  /** Optional; shared widgets fall back to a keyboard-driven `<div tabIndex>`. */
  CaptureSurface?: (props: CaptureSurfaceProps) => ReactElement | null;
}

const PrimitivesContext = createContext<HyperledPrimitives | null>(null);

export function HyperledPrimitivesProvider({
  primitives,
  children,
}: {
  primitives: HyperledPrimitives;
  children: ReactNode;
}) {
  return (
    <PrimitivesContext.Provider value={primitives}>
      {children}
    </PrimitivesContext.Provider>
  );
}

export function useHyperledPrimitives(): HyperledPrimitives {
  const ctx = useContext(PrimitivesContext);
  if (!ctx) {
    throw new Error("useHyperledPrimitives must be used inside HyperledPrimitivesProvider");
  }
  return ctx;
}
