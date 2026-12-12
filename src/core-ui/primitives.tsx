/**
 * Platform-agnostic UI widget primitives adapter for `@hyperled/ui`.
 *
 * Allows shared feature tabs (such as `LedHardwareEditor`) to render with native
 * `@decky/ui` gamepad-navigable controls inside SteamOS Gaming Mode and clean
 * responsive HTML/CSS widgets inside the standalone/Desktop Mode Web UI.
 */
import { ReactElement, ReactNode, createContext, useContext } from "react";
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

export interface HyperledPrimitives {
  Section: (props: SectionProps) => ReactElement | null;
  Row: (props: RowProps) => ReactElement | null;
  Toggle: (props: ToggleProps) => ReactElement | null;
  Slider: (props: SliderProps) => ReactElement | null;
  Dropdown: (props: DropdownProps) => ReactElement | null;
  TextInput: (props: TextInputProps) => ReactElement | null;
  Button: (props: ButtonProps) => ReactElement | null;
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
