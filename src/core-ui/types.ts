/**
 * Shared TypeScript types for `@hyperled/ui` LED Hardware, 2D Perimeter Layout,
 * RGB Byte-Order Wizard, and cross-platform Transport/Primitives adapters.
 */

export type LedLayoutStartPosition =
  | "bottom-left"
  | "bottom-center"
  | "bottom-right"
  | "top-left"
  | "top-right";

export type LedLayoutDirection = "cw" | "ccw";

export interface LedLayoutParams {
  top: number;
  bottom: number;
  left: number;
  right: number;
  gap_count: number;
  gap_position: "center" | number;
  start_position: LedLayoutStartPosition;
  start_offset: number;
  direction: LedLayoutDirection;
  corner_leds: boolean;
  h_depth_pct: number;
  v_depth_pct: number;
  edge_gap_pct: number;
}

export interface HyperhdrLedRect {
  hmin: number;
  hmax: number;
  vmin: number;
  vmax: number;
}

export interface LedDriverFieldSchema {
  key: string;
  title: string;
  type: string;
  default?: unknown;
  enum?: unknown[] | null;
  minimum?: number;
  maximum?: number;
}

export interface LedDriverDescriptor {
  type: string;
  label: string;
  category: "network" | "serial" | "other";
  supports_discover: boolean;
  supports_identify: boolean;
  defaults: Record<string, unknown>;
  fields: LedDriverFieldSchema[];
}

export interface DiscoveredLedDevice {
  driver: string;
  value: string;
  label: string;
}

export interface LedHardwareState {
  running: boolean;
  led_device_enabled: boolean;
  device: Record<string, unknown>;
  leds: HyperhdrLedRect[];
  layout_params: LedLayoutParams;
  drivers: LedDriverDescriptor[];
}

export interface UiOptionEntry {
  data: string;
  label: string;
}
