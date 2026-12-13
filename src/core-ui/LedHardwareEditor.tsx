/**
 * Shared LED Hardware & 2D Perimeter Layout Wizard (`@hyperled/ui`).
 *
 * Renders identically across SteamOS Gaming Mode (via `@decky/ui` gamepad
 * primitives) and the Desktop/Phone Local Web UI (via responsive web primitives):
 * 1. **Controller Configuration**: Guided setup for WLED, Adalight/Serial, DDP,
 *    UDP Raw, Philips Hue, Nanoleaf, Skydimo, TPM2, Karatelight, and schema
 *    fallback for all compiled HyperHDR drivers, with one-click Auto-Discover
 *    and Blink/Identify.
 * 2. **2-Click RGB Byte-Order Wizard**: Emits solid Red and Green test frames
 *    and computes the exact physical `colorOrder` (`rgb`, `grb`, `bgr`, etc.).
 * 3. **2D LED Strip Perimeter Layout Builder**: Live interactive SVG preview
 *    with edge counts, bottom stand gap, start corner, CW/CCW direction,
 *    sampling depth, live `ledcolors` strip preview, and physical LED #1 +
 *    direction highlight test.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { LedPerimeterEdge, LedPerimeterSvg } from "./LedPerimeterSvg";
import { LedPickerOverlay } from "./LedPickerOverlay";
import {
  FocusGroupProps,
  NumberStepperProps,
  useHyperledPrimitives,
} from "./primitives";
import {
  TransportNotificationTone,
  useHyperledTransport,
} from "./transport";
import {
  DiscoveredLedDevice,
  HyperhdrLedRect,
  LedDriverDescriptor,
  LedHardwareState,
  LedLayoutDirection,
  LedLayoutParams,
  LedLayoutStartPosition,
  UiOptionEntry,
} from "./types";

const COLOR_ORDER_OPTIONS: UiOptionEntry[] = [
  { data: "rgb", label: "RGB" },
  { data: "grb", label: "GRB (WS2812B / SK6812 common)" },
  { data: "bgr", label: "BGR (APA102 / SK9822 common)" },
  { data: "rbg", label: "RBG" },
  { data: "gbr", label: "GBR" },
  { data: "brg", label: "BRG" },
];

const START_POSITION_OPTIONS: UiOptionEntry[] = [
  { data: "bottom-left", label: "Bottom-Left Corner" },
  { data: "bottom-center", label: "Bottom-Center (Right of Stand Gap)" },
  { data: "bottom-right", label: "Bottom-Right Corner" },
  { data: "top-left", label: "Top-Left Corner" },
  { data: "top-right", label: "Top-Right Corner" },
];

const DIRECTION_OPTIONS: UiOptionEntry[] = [
  { data: "cw", label: "Clockwise (Facing Front of Screen)" },
  { data: "ccw", label: "Counter-Clockwise (Facing Front of Screen)" },
];

const SERIAL_BAUD_OPTIONS: UiOptionEntry[] = [
  { data: "115200", label: "115,200 bps" },
  { data: "230400", label: "230,400 bps" },
  { data: "460800", label: "460,800 bps" },
  { data: "500000", label: "500,000 bps" },
  { data: "921600", label: "921,600 bps" },
  { data: "1000000", label: "1,000,000 bps (1 Mbps — Adalight/AWA)" },
  { data: "1500000", label: "1,500,000 bps" },
  { data: "2000000", label: "2,000,000 bps (2 Mbps — ESP32/RP2040)" },
];

const DEFAULT_LAYOUT: LedLayoutParams = {
  top: 32,
  bottom: 32,
  left: 18,
  right: 18,
  gap_count: 0,
  gap_position: "center",
  start_position: "bottom-left",
  start_offset: 0,
  direction: "cw",
  corner_leds: true,
  h_depth_pct: 8,
  v_depth_pct: 8,
  edge_gap_pct: 0,
};

/** Client-side mirror of `hyperled_core.generate_led_layout` for instant 60fps SVG preview. */
export function computePreviewLedRects(params: LedLayoutParams): HyperhdrLedRect[] {
  const top = Math.max(0, Math.min(512, Math.round(params.top)));
  const bottom = Math.max(0, Math.min(512, Math.round(params.bottom)));
  const left = Math.max(0, Math.min(512, Math.round(params.left)));
  const right = Math.max(0, Math.min(512, Math.round(params.right)));
  const gapCount = bottom > 0 ? Math.max(0, Math.min(512, Math.round(params.gap_count))) : 0;

  const inset = Math.max(0, Math.min(20, params.edge_gap_pct)) / 100;
  const span = Math.max(0.02, 1 - 2 * inset);
  const hDepth = Math.min(span * 0.5, (Math.max(1, Math.min(45, params.h_depth_pct)) / 100) * span);
  const vDepth = Math.min(span * 0.5, (Math.max(1, Math.min(45, params.v_depth_pct)) / 100) * span);

  const xMin = inset;
  const xMax = 1 - inset;
  const yMin = inset;
  const yMax = 1 - inset;

  const sideTop = params.corner_leds || top === 0 ? yMin : Math.min(yMax, yMin + vDepth);
  const sideBot = params.corner_leds || bottom === 0 ? yMax : Math.max(sideTop, yMax - vDepth);
  const sideSpan = Math.max(0.01, sideBot - sideTop);

  const rd = (v: number) => Math.round(Math.max(0, Math.min(1, v)) * 10000) / 10000;
  const ring: HyperhdrLedRect[] = [];

  if (left > 0) {
    const step = sideSpan / left;
    for (let i = 0; i < left; i++) {
      ring.push({
        hmin: rd(xMin),
        hmax: rd(xMin + hDepth),
        vmin: rd(sideBot - (i + 1) * step),
        vmax: rd(sideBot - i * step),
      });
    }
  }
  const idxTopLeft = ring.length;

  if (top > 0) {
    const step = span / top;
    for (let i = 0; i < top; i++) {
      ring.push({
        hmin: rd(xMin + i * step),
        hmax: rd(xMin + (i + 1) * step),
        vmin: rd(yMin),
        vmax: rd(yMin + vDepth),
      });
    }
  }
  const idxTopRight = ring.length;

  if (right > 0) {
    const step = sideSpan / right;
    for (let i = 0; i < right; i++) {
      ring.push({
        hmin: rd(xMax - hDepth),
        hmax: rd(xMax),
        vmin: rd(sideTop + i * step),
        vmax: rd(sideTop + (i + 1) * step),
      });
    }
  }
  const idxBottomRight = ring.length;
  let idxBottomCenter = ring.length;

  if (bottom > 0) {
    const totalSlots = bottom + gapCount;
    const step = span / totalSlots;
    const gapLeft =
      params.gap_position === "center"
        ? Math.floor(bottom / 2)
        : Math.max(0, Math.min(bottom, Math.round(Number(params.gap_position) || 0)));
    const gapRight = bottom - gapLeft;

    for (let slot = 0; slot < totalSlots; slot++) {
      if (slot >= gapRight && slot < gapRight + gapCount) continue;
      if (slot === gapRight + gapCount) idxBottomCenter = ring.length;
      ring.push({
        hmin: rd(xMax - (slot + 1) * step),
        hmax: rd(xMax - slot * step),
        vmin: rd(yMax - vDepth),
        vmax: rd(yMax),
      });
    }
    if (gapCount === 0) {
      idxBottomCenter = idxBottomRight + Math.floor(bottom / 2);
    }
  }

  const n = ring.length;
  if (n === 0) return [];

  const mod = (a: number, m: number) => ((a % m) + m) % m;
  const anchorMap: Record<LedLayoutStartPosition, number> = {
    "bottom-left": 0,
    "top-left": mod(idxTopLeft, n),
    "top-right": mod(idxTopRight, n),
    "bottom-right": mod(idxBottomRight, n),
    "bottom-center": mod(idxBottomCenter, n),
  };
  const anchor = anchorMap[params.start_position] ?? 0;
  const offset = Math.round(params.start_offset || 0);

  if (params.direction === "cw") {
    const startIdx = mod(anchor + offset, n);
    return [...ring.slice(startIdx), ...ring.slice(0, startIdx)];
  }
  const firstCcw = mod(anchor - 1 - offset, n);
  const out: HyperhdrLedRect[] = [];
  for (let k = 0; k < n; k++) {
    out.push(ring[mod(firstCcw - k, n)]);
  }
  return out;
}

type FeedbackScope = "top" | "hardware" | "wizard" | "layout" | "save";

interface ScopedFeedback {
  scope: FeedbackScope;
  text: string;
  isError: boolean;
}

function DefaultFocusGroup({ className, style, children }: FocusGroupProps) {
  return (
    <div className={className} style={style}>
      {children}
    </div>
  );
}

function DefaultNumberStepper({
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
  const [focused, setFocused] = useState(false);
  const clamp = (n: number) => Math.max(min, Math.min(max, Math.round(n)));
  const isVertical = orientation === "vertical";

  const btnStyle = {
    width: isVertical ? "100%" : "30px",
    height: "28px",
    borderRadius: "5px",
    border: "1px solid rgba(255, 255, 255, 0.2)",
    backgroundColor: "rgba(255, 255, 255, 0.08)",
    color: "#ffffff",
    fontSize: "15px",
    fontWeight: 700,
    cursor: disabled ? "not-allowed" : "pointer",
  } as const;

  const inputEl = (
    <input
      type="number"
      min={min}
      max={max}
      step={step}
      disabled={disabled}
      value={value}
      aria-label={label}
      onChange={(e) => {
        const parsed = Number.parseInt(e.target.value, 10);
        if (Number.isFinite(parsed)) onChange(clamp(parsed));
      }}
      style={{
        width: isVertical ? "100%" : "54px",
        height: "28px",
        textAlign: "center",
        fontSize: "14px",
        fontWeight: 700,
        fontVariantNumeric: "tabular-nums",
        color: "#ffffff",
        backgroundColor: "rgba(0, 0, 0, 0.35)",
        border: "1px solid rgba(255, 255, 255, 0.2)",
        borderRadius: "5px",
        boxSizing: "border-box",
      }}
    />
  );

  const decBtn = (
    <button
      type="button"
      disabled={disabled || value <= min}
      aria-label={`Decrease ${label}`}
      onClick={(e) => onChange(clamp(value - (e.shiftKey ? coarseStep : step)))}
      style={btnStyle}
    >
      −
    </button>
  );

  const incBtn = (
    <button
      type="button"
      disabled={disabled || value >= max}
      aria-label={`Increase ${label}`}
      onClick={(e) => onChange(clamp(value + (e.shiftKey ? coarseStep : step)))}
      style={btnStyle}
    >
      +
    </button>
  );

  return (
    <div
      className="hyperled-stepper-card"
      onFocus={() => {
        setFocused(true);
        onFocusChange?.(true);
      }}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          setFocused(false);
          onFocusChange?.(false);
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
        backgroundColor: focused
          ? "rgba(26, 159, 255, 0.14)"
          : "rgba(255, 255, 255, 0.05)",
        border: focused
          ? "1px solid rgba(26, 159, 255, 0.7)"
          : "1px solid rgba(255, 255, 255, 0.14)",
        boxSizing: "border-box",
      }}
    >
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: isVertical ? "center" : "flex-start",
          minWidth: isVertical ? 0 : "54px",
        }}
      >
        <span
          style={{
            fontSize: "10.5px",
            fontWeight: 700,
            letterSpacing: "0.06em",
            textTransform: "uppercase",
            color: focused ? "#80d8ff" : "rgba(255, 255, 255, 0.72)",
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
            }}
          >
            {sublabel}
          </span>
        )}
      </div>
      {isVertical ? (
        <>
          {incBtn}
          {inputEl}
          {decBtn}
        </>
      ) : (
        <>
          {decBtn}
          {inputEl}
          {incBtn}
        </>
      )}
    </div>
  );
}

export function LedHardwareEditor({
  onHardwareSaved,
  onFullscreenPickerChange,
}: {
  onHardwareSaved?: () => void;
  /**
   * Notified when the full-screen LED picker opens / closes so the host can
   * stop its own B / Cancel handling (e.g. closing the settings modal).
   */
  onFullscreenPickerChange?: (open: boolean) => void;
}) {
  const transport = useHyperledTransport();
  const {
    Section,
    Row,
    Toggle,
    Slider,
    Dropdown,
    TextInput,
    Button,
    NumberStepper: PrimitiveNumberStepper,
    FocusGroup: PrimitiveFocusGroup,
  } = useHyperledPrimitives();
  const NumberStepper = PrimitiveNumberStepper ?? DefaultNumberStepper;
  const FocusGroup = PrimitiveFocusGroup ?? DefaultFocusGroup;

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [daemonRunning, setDaemonRunning] = useState(false);
  const [drivers, setDrivers] = useState<LedDriverDescriptor[]>([]);
  const [deviceCfg, setDeviceCfg] = useState<Record<string, unknown>>({
    type: "wled",
    host: "",
    colorOrder: "rgb",
  });
  const [layout, setLayout] = useState<LedLayoutParams>(DEFAULT_LAYOUT);
  const [discovered, setDiscovered] = useState<DiscoveredLedDevice[]>([]);
  const [discovering, setDiscovering] = useState(false);
  const [identifying, setIdentifying] = useState(false);
  const [testingDirection, setTestingDirection] = useState(false);
  const [blinkingLedIndex, setBlinkingLedIndex] = useState<number | null>(null);
  const [livePreview, setLivePreview] = useState(false);
  const [liveColors, setLiveColors] = useState<[number, number, number][] | undefined>(
    undefined
  );
  const [liveVideo, setLiveVideo] = useState(false);
  const [liveVideoSrc, setLiveVideoSrc] = useState<string | undefined>(undefined);
  const [liveVideoStatusText, setLiveVideoStatusText] = useState<string>("");

  // 2-step RGB byte-order wizard state
  const [wizardStep, setWizardStep] = useState<"idle" | "red" | "green">("idle");
  const [wizardRedSeen, setWizardRedSeen] = useState<string>("");

  const [feedback, setFeedback] = useState<ScopedFeedback | null>(null);
  const mountedRef = useRef(true);
  const feedbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearFeedbackTimer = useCallback(() => {
    if (feedbackTimerRef.current !== null) {
      clearTimeout(feedbackTimerRef.current);
      feedbackTimerRef.current = null;
    }
  }, []);

  const clearFeedback = useCallback(
    (clearHostNotification = false) => {
      clearFeedbackTimer();
      setFeedback(null);
      if (clearHostNotification) {
        transport.clearNotification?.();
      }
    },
    [clearFeedbackTimer, transport]
  );

  const showFeedback = useCallback(
    (
      scope: FeedbackScope,
      text: string,
      isError: boolean,
      timeoutMs = 5000,
      tone?: TransportNotificationTone
    ) => {
      clearFeedbackTimer();
      const resolvedTone: TransportNotificationTone = isError
        ? "error"
        : tone ?? "success";
      if (transport.notify) {
        setFeedback(null);
        transport.notify(text, {
          isError,
          tone: resolvedTone,
          durationMs: timeoutMs,
        });
        return;
      }
      setFeedback({ scope, text, isError });
      if (timeoutMs > 0) {
        feedbackTimerRef.current = setTimeout(() => {
          feedbackTimerRef.current = null;
          if (mountedRef.current) {
            setFeedback(null);
          }
        }, timeoutMs);
      }
    },
    [clearFeedbackTimer, transport]
  );

  const [pickerOpen, setPickerOpen] = useState(false);
  const [activeEdge, setActiveEdge] = useState<LedPerimeterEdge | null>(null);
  const pickerTriggerRef = useRef<HTMLDivElement | null>(null);
  const onPickerChangeRef = useRef(onFullscreenPickerChange);
  onPickerChangeRef.current = onFullscreenPickerChange;

  useEffect(() => {
    onPickerChangeRef.current?.(pickerOpen);
  }, [pickerOpen]);

  // Never leave the host thinking the picker is open after unmount.
  useEffect(() => () => onPickerChangeRef.current?.(false), []);

  const closePicker = useCallback(() => {
    setPickerOpen(false);
    setLiveVideo(false);
    setLiveVideoSrc(undefined);
    setLiveVideoStatusText("");
    // Return controller focus to the "Open" button once the overlay is gone.
    setTimeout(() => {
      pickerTriggerRef.current
        ?.querySelector<HTMLElement>("button")
        ?.focus({ preventScroll: true });
    }, 30);
  }, []);
  const testTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearTestTimer = useCallback(() => {
    if (testTimerRef.current !== null) {
      clearTimeout(testTimerRef.current);
      testTimerRef.current = null;
    }
  }, []);

  const loadState = useCallback(async () => {
    setLoading(true);
    try {
      const state = await transport.call<LedHardwareState>("get_led_hardware_state");
      if (!mountedRef.current || !state) return;
      setDaemonRunning(Boolean(state.running));
      if (Array.isArray(state.drivers) && state.drivers.length > 0) {
        setDrivers(state.drivers);
      }
      if (state.device && typeof state.device === "object") {
        setDeviceCfg(state.device);
      }
      if (state.layout_params && typeof state.layout_params === "object") {
        setLayout({ ...DEFAULT_LAYOUT, ...state.layout_params });
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        showFeedback(
          "top",
          `Failed loading LED Hardware state: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [showFeedback, transport]);

  useEffect(() => {
    mountedRef.current = true;
    void loadState();
    return () => {
      mountedRef.current = false;
      clearTestTimer();
      clearFeedbackTimer();
      void transport.call("stop_led_wizard_test").catch(() => {});
      void transport.call("stop_live_video_stream").catch(() => {});
    };
  }, [clearFeedbackTimer, clearTestTimer, loadState, transport]);

  // Poll live LED strip colors at ~5 Hz when live perimeter preview is enabled.
  useEffect(() => {
    if (!livePreview || (!daemonRunning && !pickerOpen)) {
      setLiveColors(undefined);
      return;
    }
    let active = true;
    let inFlight = false;
    const poll = async () => {
      if (!active || inFlight) return;
      inFlight = true;
      try {
        const res = await transport.call<{ colors?: [number, number, number][] }>(
          "sample_live_led_colors"
        );
        if (active && Array.isArray(res?.colors) && res.colors.length > 0) {
          setDaemonRunning(true);
          setLiveColors(res.colors);
        }
      } catch {
        // Ignore transient poll misses
      } finally {
        inFlight = false;
      }
    };
    void poll();
    const timer = setInterval(() => void poll(), 200);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [livePreview, daemonRunning, pickerOpen, transport]);

  // Stream live captured video frames into the full-screen LED picker when Y is toggled on.
  useEffect(() => {
    if (!pickerOpen || !liveVideo) {
      setLiveVideoSrc(undefined);
      setLiveVideoStatusText("");
      return;
    }
    let active = true;
    let inFlight = false;
    let lastSeq = 0;

    const pollVideo = async () => {
      if (!active || inFlight) return;
      inFlight = true;
      try {
        const res = await transport.call<{
          ok?: boolean;
          running?: boolean;
          bridge_running?: boolean;
          unchanged?: boolean;
          seq?: number;
          frame?: string | null;
          reason?: string;
        }>("sample_live_video_frame", lastSeq);
        if (!active || !res) return;
        if (typeof res.running === "boolean") {
          setDaemonRunning(res.running);
        }
        if (!res.running) {
          lastSeq = 0;
          setLiveVideoSrc(undefined);
          setLiveVideoStatusText(
            "HyperHDR is stopped — start HyperHDR & Screen Capture to stream video"
          );
        } else if (!res.bridge_running) {
          lastSeq = 0;
          setLiveVideoSrc(undefined);
          setLiveVideoStatusText(
            "Screen Capture is paused or stopped — start Screen Capture to see live video"
          );
        } else if (res.unchanged) {
          setLiveVideoStatusText("");
        } else if (
          typeof res.frame === "string" &&
          res.frame.startsWith("data:image/")
        ) {
          if (typeof res.seq === "number") {
            lastSeq = res.seq;
          }
          setLiveVideoSrc(res.frame);
          setLiveVideoStatusText("");
        } else {
          setLiveVideoStatusText("Waiting for live video frames...");
        }
      } catch {
        if (active) {
          setLiveVideoStatusText("Unable to read live video stream");
        }
      } finally {
        inFlight = false;
      }
    };

    void pollVideo();
    const timer = setInterval(() => void pollVideo(), 110);
    return () => {
      active = false;
      clearInterval(timer);
      void transport.call("stop_live_video_stream").catch(() => {});
    };
  }, [pickerOpen, liveVideo, transport]);

  const previewLeds = useMemo(() => computePreviewLedRects(layout), [layout]);

  const activeType = String(deviceCfg.type || "wled").trim();
  const activeDriver = useMemo(
    () => drivers.find((d) => d.type === activeType) ?? null,
    [drivers, activeType]
  );

  const driverOptions: UiOptionEntry[] = useMemo(() => {
    const opts = drivers.map((d) => ({ data: d.type, label: d.label }));
    if (activeType && !opts.some((o) => o.data === activeType)) {
      opts.push({ data: activeType, label: activeType });
    }
    return opts;
  }, [drivers, activeType]);

  const handleDriverTypeChange = (nextType: string) => {
    const desc = drivers.find((d) => d.type === nextType);
    const defaults = desc?.defaults ?? { type: nextType };
    setDiscovered([]);
    setDeviceCfg((prev) => ({
      ...defaults,
      type: nextType,
      colorOrder: String(prev.colorOrder || defaults.colorOrder || "rgb"),
    }));
  };

  const discoveryTargetKey = useMemo(() => {
    if (activeType === "philipshue" || activeDriver?.category === "serial") {
      return "output";
    }
    const fieldKeys = new Set((activeDriver?.fields ?? []).map((f) => f.key));
    if (fieldKeys.has("host")) return "host";
    if (fieldKeys.has("output")) return "output";
    if (fieldKeys.has("homeAssistantHost")) return "homeAssistantHost";
    if (fieldKeys.has("serial")) return "serial";
    return "host";
  }, [activeDriver, activeType]);

  const handleDiscover = async () => {
    if (discovering) return;
    setDiscovering(true);
    clearFeedback();
    try {
      const list = await transport.call<DiscoveredLedDevice[]>(
        "discover_led_devices",
        activeType
      );
      if (!mountedRef.current) return;
      const items = Array.isArray(list) ? list : [];
      setDiscovered(items);
      if (items.length > 0) {
        const firstVal = items[0].value;
        setDeviceCfg((prev) =>
          prev[discoveryTargetKey] ? prev : { ...prev, [discoveryTargetKey]: firstVal }
        );
        showFeedback(
          "hardware",
          `Discovered ${items.length} ${activeType.toUpperCase()} device(s)`,
          false,
          5000
        );
      } else {
        showFeedback(
          "hardware",
          `No ${activeType.toUpperCase()} devices discovered automatically—enter host/port or serial path manually.`,
          false,
          5000,
          "info"
        );
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        showFeedback(
          "hardware",
          `Discovery failed: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    } finally {
      if (mountedRef.current) setDiscovering(false);
    }
  };

  const handleIdentify = async () => {
    if (identifying) return;
    setIdentifying(true);
    clearTestTimer();
    setTestingDirection(false);
    setBlinkingLedIndex(null);
    try {
      const res = await transport.call<{ ok: boolean; message: string }>(
        "identify_led_device",
        activeType,
        {
          ...deviceCfg,
          currentLedCount: previewLeds.length,
          hardwareLedCount: Math.max(1, previewLeds.length),
        }
      );
      if (mountedRef.current) {
        showFeedback(
          "hardware",
          res?.message || "Sent blink/identify signal to controller",
          !res?.ok,
          5000
        );
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        showFeedback(
          "hardware",
          `Identify failed: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    } finally {
      if (mountedRef.current) setIdentifying(false);
    }
  };

  const handleSaveAll = async () => {
    if (saving) return;
    setSaving(true);
    clearFeedback();
    try {
      const payloadCfg: Record<string, unknown> = {
        ...deviceCfg,
        type: activeType,
        currentLedCount: previewLeds.length,
        hardwareLedCount: Math.max(1, previewLeds.length),
      };
      const res = await transport.call<{ ok: boolean; message: string; running?: boolean }>(
        "save_led_hardware_config",
        payloadCfg,
        layout
      );
      if (!mountedRef.current) return;
      if (typeof res?.running === "boolean") {
        setDaemonRunning(res.running);
      }
      showFeedback(
        "save",
        res?.message ||
          `Saved ${activeType.toUpperCase()} controller and ${previewLeds.length}-LED layout`,
        res?.ok === false,
        5000
      );
      if (res?.ok !== false) {
        if (!transport.notify) {
          transport.toast?.(
            "LED Hardware Saved",
            `Applied ${activeType.toUpperCase()} (${previewLeds.length} LEDs)`
          );
        }
        onHardwareSaved?.();
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        showFeedback(
          "save",
          `Save failed: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    } finally {
      if (mountedRef.current) setSaving(false);
    }
  };

  const startRgbWizard = async () => {
    try {
      await transport.call("run_rgb_wizard_stage", "red");
      if (mountedRef.current) {
        setWizardRedSeen("");
        setWizardStep("red");
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        showFeedback(
          "wizard",
          `Start HyperHDR first to run the live RGB wizard (${err instanceof Error ? err.message : String(err)})`,
          true,
          6000
        );
      }
    }
  };

  const pickRedSeen = async (seen: "r" | "g" | "b") => {
    setWizardRedSeen(seen);
    try {
      await transport.call("run_rgb_wizard_stage", "green");
      if (mountedRef.current) {
        setWizardStep("green");
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        showFeedback(
          "wizard",
          `RGB wizard step failed: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    }
  };

  const pickGreenSeen = async (seen: "r" | "g" | "b") => {
    try {
      const currentOrder = String(deviceCfg.colorOrder || "rgb");
      const res = await transport.call<{ color_order: string }>(
        "complete_rgb_wizard",
        wizardRedSeen,
        seen,
        currentOrder
      );
      if (!mountedRef.current) return;
      const nextOrder = res?.color_order || currentOrder;
      setDeviceCfg((prev) => ({ ...prev, colorOrder: nextOrder }));
      setWizardStep("idle");
      showFeedback(
        "wizard",
        `Detected RGB byte order: ${nextOrder.toUpperCase()} — click Save LED Hardware & Layout to persist`,
        false,
        6000
      );
    } catch (err: unknown) {
      if (mountedRef.current) {
        showFeedback(
          "wizard",
          `Could not resolve RGB order: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    }
  };

  const cancelRgbWizard = async () => {
    setWizardStep("idle");
    await transport.call("stop_led_wizard_test").catch(() => {});
  };

  const handleTestDirection = async () => {
    clearTestTimer();
    setBlinkingLedIndex(null);
    if (testingDirection) {
      setTestingDirection(false);
      clearFeedback(true);
      await transport.call("stop_led_wizard_test").catch(() => {});
      return;
    }
    setTestingDirection(true);
    try {
      const res = await transport.call<{ ok?: boolean; duration_ms?: number }>(
        "test_led_layout_direction",
        previewLeds.length,
        layout
      );
      if (mountedRef.current) {
        const durMs = Math.max(2000, Number(res?.duration_ms) || 8500);
        showFeedback(
          "layout",
          "Highlighting physical LED #1 and chasing along the wiring direction (#1 → #2 → ...) — watch your strip to verify start corner and direction",
          false,
          Math.min(durMs, 6000),
          "info"
        );
        testTimerRef.current = setTimeout(() => {
          if (mountedRef.current) setTestingDirection(false);
        }, durMs);
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        setTestingDirection(false);
        showFeedback(
          "layout",
          `LED #1 test failed: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    }
  };

  const handleToggleLivePreview = () => {
    const next = !livePreview;
    setLivePreview(next);
    if (next) {
      clearTestTimer();
      setBlinkingLedIndex(null);
      setTestingDirection(false);
      void transport
        .call<{ ok?: boolean; running?: boolean }>("enable_live_leds_output")
        .then((res) => {
          if (mountedRef.current && res?.running) {
            setDaemonRunning(true);
          }
        })
        .catch(() => {});
    }
    showFeedback(
      "layout",
      next
        ? "Streaming live LED strip colors to the 2D preview"
        : "Paused live LED color preview",
      false,
      3000,
      "info"
    );
  };

  const handlePickerToggleLiveLeds = useCallback(() => {
    // If live LEDs are already active on the diagram but a single-LED blink test
    // is currently masking the physical strip, clear the blink mask immediately.
    if (livePreview && (blinkingLedIndex !== null || testingDirection)) {
      clearTestTimer();
      setBlinkingLedIndex(null);
      setTestingDirection(false);
      void transport.call("enable_live_leds_output").catch(() => {});
      return;
    }
    const next = !livePreview;
    setLivePreview(next);
    if (next) {
      clearTestTimer();
      setBlinkingLedIndex(null);
      setTestingDirection(false);
      void transport
        .call<{ ok?: boolean; running?: boolean }>("enable_live_leds_output")
        .then((res) => {
          if (mountedRef.current && res?.running) {
            setDaemonRunning(true);
          }
        })
        .catch(() => {});
    }
  }, [blinkingLedIndex, clearTestTimer, livePreview, testingDirection, transport]);

  const handlePickerToggleLiveVideo = useCallback(() => {
    setLiveVideo((prev) => !prev);
  }, []);

  const handleBlinkSingleLed = async (ledIdx: number) => {
    if (!daemonRunning) {
      showFeedback(
        "layout",
        "Start HyperHDR first to blink an individual physical LED",
        true,
        5000
      );
      return;
    }
    clearTestTimer();
    setTestingDirection(false);
    setBlinkingLedIndex(ledIdx);
    try {
      const res = await transport.call<{ ok?: boolean; duration_ms?: number }>(
        "blink_physical_led",
        ledIdx,
        previewLeds.length,
        layout
      );
      if (mountedRef.current) {
        const durMs = Math.max(1500, Number(res?.duration_ms) || 4500);
        if (!pickerOpen) {
          showFeedback(
            "layout",
            `Blinking only physical LED #${ledIdx + 1} (Red → Green → Blue)`,
            false,
            Math.min(durMs, 4500),
            "info"
          );
        }
        testTimerRef.current = setTimeout(() => {
          if (mountedRef.current) setBlinkingLedIndex(null);
        }, durMs);
      }
    } catch (err: unknown) {
      if (mountedRef.current) {
        setBlinkingLedIndex(null);
        showFeedback(
          "layout",
          `Blink LED #${ledIdx + 1} failed: ${err instanceof Error ? err.message : String(err)}`,
          true,
          6000
        );
      }
    }
  };

  const isNetworkDriver =
    activeDriver?.category === "network" ||
    ["wled", "ddp", "hyperk", "udpraw", "philipshue", "nanoleaf", "cololight"].includes(
      activeType
    );
  const isSerialDriver =
    activeDriver?.category === "serial" ||
    ["adalight", "skydimo", "tpm2", "karate", "atmo", "sedu"].includes(activeType);

  const renderFeedbackRow = (scope: FeedbackScope) => {
    if (!feedback || feedback.scope !== scope) return null;
    return (
      <Row>
        <div
          style={{
            padding: "9px 12px",
            borderRadius: "6px",
            fontSize: "12px",
            lineHeight: 1.4,
            backgroundColor: feedback.isError
              ? "rgba(244, 67, 54, 0.16)"
              : "rgba(26, 159, 255, 0.16)",
            border: feedback.isError
              ? "1px solid rgba(244, 67, 54, 0.45)"
              : "1px solid rgba(26, 159, 255, 0.45)",
            color: feedback.isError ? "#ff8a80" : "#bfe3ff",
            width: "100%",
            boxSizing: "border-box",
          }}
        >
          {feedback.text}
        </div>
      </Row>
    );
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
      {feedback?.scope === "top" && <Section>{renderFeedbackRow("top")}</Section>}

      <Section>
        <Row>
          <Button
            variant="primary"
            disabled={saving || previewLeds.length === 0}
            onClick={() => void handleSaveAll()}
          >
            {saving
              ? "Saving LED Hardware & Layout..."
              : `Save LED Hardware & ${previewLeds.length}-LED Layout`}
          </Button>
        </Row>
        {renderFeedbackRow("save")}
      </Section>

      <Section title="1. LED Controller Hardware">
        <Row>
          <Dropdown
            label="Controller Type"
            description="Select your physical LED strip controller driver"
            options={driverOptions}
            selectedOption={activeType}
            disabled={loading}
            onChange={(opt) => handleDriverTypeChange(opt.data)}
          />
        </Row>

        {(activeDriver?.supports_discover || activeDriver?.supports_identify !== false) &&
          activeType !== "file" && (
            <>
              <Row>
                <div style={{ display: "flex", gap: "8px", width: "100%", flexWrap: "wrap" }}>
                  {activeDriver?.supports_discover && (
                    <Button
                      onClick={() => void handleDiscover()}
                      disabled={discovering || !daemonRunning}
                    >
                      {discovering ? "Scanning..." : `Scan for ${activeType.toUpperCase()} Devices`}
                    </Button>
                  )}
                  {activeDriver?.supports_identify !== false && (
                    <Button
                      onClick={() => void handleIdentify()}
                      disabled={
                        identifying ||
                        (!daemonRunning && !["wled", "ddp", "hyperk", "udpraw"].includes(activeType))
                      }
                    >
                      {identifying ? "Blinking..." : "Blink / Identify LEDs"}
                    </Button>
                  )}
                </div>
              </Row>
              {renderFeedbackRow("hardware")}
            </>
          )}

        {discovered.length > 0 && (
          <Row>
            <Dropdown
              label="Discovered Hardware"
              description="Pick a detected controller on your LAN or USB bus"
              options={discovered.map((d) => ({ data: d.value, label: d.label }))}
              selectedOption={String(
                deviceCfg[discoveryTargetKey] || discovered[0].value
              )}
              onChange={(opt) => {
                setDeviceCfg((prev) => ({ ...prev, [discoveryTargetKey]: opt.data }));
              }}
            />
          </Row>
        )}

        {isNetworkDriver && activeType !== "philipshue" && (
          <>
            <Row>
              <TextInput
                label="Controller Hostname or IP"
                description="IPv4 address or .local mDNS hostname (e.g. 192.168.1.50 or wled.local)"
                value={String(deviceCfg.host ?? "")}
                placeholder="192.168.1.50"
                onChange={(v) => setDeviceCfg((prev) => ({ ...prev, host: v.trim() }))}
              />
            </Row>
            {("port" in deviceCfg || activeType === "wled" || activeType === "ddp" || activeType === "hyperk" || activeType === "udpraw") && (
              <Row>
                <TextInput
                  label="Streaming Port"
                  description={
                    activeType === "wled"
                      ? "WLED UDP realtime port (default 19446 or 21324)"
                      : activeType === "ddp" || activeType === "hyperk"
                      ? "DDP / Hyperk UDP port (default 4048)"
                      : "Target UDP/TCP port"
                  }
                  value={String(
                    deviceCfg.port ??
                      (activeType === "ddp" || activeType === "hyperk"
                        ? 4048
                        : activeType === "udpraw"
                        ? 5568
                        : 19446)
                  )}
                  onChange={(v) => {
                    const num = Number.parseInt(v, 10);
                    setDeviceCfg((prev) => ({
                      ...prev,
                      port: Number.isFinite(num) && num > 0 ? num : v,
                    }));
                  }}
                />
              </Row>
            )}
            {activeType === "wled" && (
              <Row>
                <Toggle
                  label="Restore WLED State When Stopped"
                  description="Return WLED to its previous preset/power state when HyperLED stops streaming"
                  checked={Boolean(deviceCfg.restoreOriginalState ?? true)}
                  onChange={(v) =>
                    setDeviceCfg((prev) => ({ ...prev, restoreOriginalState: v }))
                  }
                />
              </Row>
            )}
            {activeType === "nanoleaf" && (
              <Row>
                <TextInput
                  label="Nanoleaf Auth Token"
                  description="Hold Nanoleaf power button 5-7s until LEDs flash, then enter token"
                  value={String(deviceCfg.token ?? "")}
                  onChange={(v) => setDeviceCfg((prev) => ({ ...prev, token: v.trim() }))}
                />
              </Row>
            )}
          </>
        )}

        {activeType === "philipshue" && (
          <>
            <Row>
              <TextInput
                label="Hue Bridge IP"
                description="IPv4 address of your Philips Hue Bridge"
                value={String(deviceCfg.output ?? "")}
                placeholder="192.168.1.20"
                onChange={(v) => setDeviceCfg((prev) => ({ ...prev, output: v.trim() }))}
              />
            </Row>
            <Row>
              <TextInput
                label="Hue Bridge Username / App Key"
                value={String(deviceCfg.username ?? "")}
                onChange={(v) => setDeviceCfg((prev) => ({ ...prev, username: v.trim() }))}
              />
            </Row>
            <Row>
              <TextInput
                label="Hue Entertainment Client Key"
                value={String(deviceCfg.clientkey ?? "")}
                onChange={(v) => setDeviceCfg((prev) => ({ ...prev, clientkey: v.trim() }))}
              />
            </Row>
          </>
        )}

        {isSerialDriver && (
          <>
            <Row>
              <TextInput
                label="Serial Device Path"
                description="Use 'auto' or an explicit device such as /dev/ttyACM0 or /dev/ttyUSB0"
                value={String(deviceCfg.output ?? "auto")}
                placeholder="auto"
                onChange={(v) => setDeviceCfg((prev) => ({ ...prev, output: v.trim() || "auto" }))}
              />
            </Row>
            <Row>
              <Dropdown
                label="Baud Rate"
                description="Serial port speed matching your controller firmware"
                options={SERIAL_BAUD_OPTIONS}
                selectedOption={String(deviceCfg.rate ?? 1000000)}
                onChange={(opt) =>
                  setDeviceCfg((prev) => ({ ...prev, rate: Number.parseInt(opt.data, 10) }))
                }
              />
            </Row>
            {activeType === "adalight" && (
              <Row>
                <Toggle
                  label="HyperHDR AWA Protocol Integrity"
                  description="Enable AWA Fletcher checksum protocol (recommended for HyperSerialESP32 / HyperSerialPico)"
                  checked={Boolean(deviceCfg.awa_mode ?? false)}
                  onChange={(v) => setDeviceCfg((prev) => ({ ...prev, awa_mode: v }))}
                />
              </Row>
            )}
          </>
        )}

        {/* Schema-driven fields for any non-curated controller driver */}
        {!isNetworkDriver &&
          !isSerialDriver &&
          activeType !== "file" &&
          (activeDriver?.fields ?? [])
            .filter((f) => f.key !== "colorOrder" && f.key !== "refreshTime")
            .slice(0, 8)
            .map((field) => {
              if (field.type === "boolean") {
                return (
                  <Row key={field.key}>
                    <Toggle
                      label={field.title}
                      checked={Boolean(deviceCfg[field.key] ?? field.default)}
                      onChange={(v) =>
                        setDeviceCfg((prev) => ({ ...prev, [field.key]: v }))
                      }
                    />
                  </Row>
                );
              }
              if (Array.isArray(field.enum) && field.enum.length > 0) {
                const enumOptions: UiOptionEntry[] = field.enum.map((val) => ({
                  data: String(val),
                  label: String(val),
                }));
                return (
                  <Row key={field.key}>
                    <Dropdown
                      label={field.title}
                      options={enumOptions}
                      selectedOption={String(
                        deviceCfg[field.key] ?? field.default ?? enumOptions[0].data
                      )}
                      onChange={(opt) =>
                        setDeviceCfg((prev) => ({
                          ...prev,
                          [field.key]:
                            field.type === "integer" && /^-?\d+$/.test(opt.data)
                              ? Number.parseInt(opt.data, 10)
                              : opt.data,
                        }))
                      }
                    />
                  </Row>
                );
              }
              return (
                <Row key={field.key}>
                  <TextInput
                    label={field.title}
                    value={String(deviceCfg[field.key] ?? field.default ?? "")}
                    onChange={(v) => {
                      const trimmed = v.trim();
                      let parsed: unknown = v;
                      if (field.type === "integer" && /^-?\d+$/.test(trimmed)) {
                        parsed = Number.parseInt(trimmed, 10);
                      } else if (
                        field.type === "number" &&
                        trimmed !== "" &&
                        Number.isFinite(Number(trimmed))
                      ) {
                        parsed = Number(trimmed);
                      }
                      setDeviceCfg((prev) => ({
                        ...prev,
                        [field.key]: parsed,
                      }));
                    }}
                  />
                </Row>
              );
            })}

        <Row>
          <Dropdown
            label="RGB Byte Order"
            description="Channel byte order expected by your physical LED strip"
            options={COLOR_ORDER_OPTIONS}
            selectedOption={String(deviceCfg.colorOrder || "rgb").toLowerCase()}
            onChange={(opt) =>
              setDeviceCfg((prev) => ({ ...prev, colorOrder: opt.data }))
            }
          />
        </Row>

        {wizardStep === "idle" ? (
          <Row>
            <Button onClick={() => void startRgbWizard()} disabled={!daemonRunning}>
              2-Click RGB Byte-Order Wizard
            </Button>
          </Row>
        ) : (
          <Row>
            <div
              style={{
                width: "100%",
                padding: "10px 12px",
                borderRadius: "6px",
                backgroundColor: "rgba(255, 255, 255, 0.06)",
                border: "1px solid rgba(255, 255, 255, 0.18)",
                display: "flex",
                flexDirection: "column",
                gap: "8px",
                boxSizing: "border-box",
              }}
            >
              <div style={{ fontSize: "13px", fontWeight: 700 }}>
                {wizardStep === "red"
                  ? "Step 1 of 2: Sending test signal #1 — what color are your physical LEDs right now?"
                  : "Step 2 of 2: Sending test signal #2 — what color are your physical LEDs now?"}
              </div>
              <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                {(["r", "g", "b"] as const)
                  .filter((c) => wizardStep === "red" || c !== wizardRedSeen)
                  .map((c) => (
                    <Button
                      key={c}
                      variant="primary"
                      onClick={() =>
                        void (wizardStep === "red" ? pickRedSeen(c) : pickGreenSeen(c))
                      }
                    >
                      {c === "r" ? "Red" : c === "g" ? "Green" : "Blue"}
                    </Button>
                  ))}
                <Button variant="danger" onClick={() => void cancelRgbWizard()}>
                  Cancel
                </Button>
              </div>
            </div>
          </Row>
        )}
        {renderFeedbackRow("wizard")}
      </Section>

      <Section title="2. 2D LED Strip Perimeter Layout">
        <Row>
          <FocusGroup
            direction="column"
            className="hyperled-layout-split"
            style={{
              width: "100%",
              padding: "12px 10px 10px 10px",
              borderRadius: "10px",
              backgroundColor: "rgba(0, 0, 0, 0.24)",
              border: "1px solid rgba(255, 255, 255, 0.09)",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: "10px",
              boxSizing: "border-box",
            }}
          >
            <NumberStepper
              label="Top"
              value={layout.top}
              min={0}
              max={200}
              step={1}
              coarseStep={5}
              orientation="horizontal"
              onChange={(v) => setLayout((prev) => ({ ...prev, top: v }))}
              onFocusChange={(f) =>
                setActiveEdge((prev) => (f ? "top" : prev === "top" ? null : prev))
              }
            />

            <FocusGroup
              direction="row"
              style={{
                width: "100%",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: "10px",
              }}
            >
              <NumberStepper
                label="Left"
                value={layout.left}
                min={0}
                max={150}
                step={1}
                coarseStep={5}
                orientation="vertical"
                onChange={(v) => setLayout((prev) => ({ ...prev, left: v }))}
                onFocusChange={(f) =>
                  setActiveEdge((prev) => (f ? "left" : prev === "left" ? null : prev))
                }
              />

              <div
                style={{
                  flex: "1 1 220px",
                  maxWidth: "420px",
                  minWidth: "180px",
                }}
              >
                <LedPerimeterSvg
                  fillContainer
                  leds={previewLeds}
                  direction={layout.direction}
                  liveColors={liveColors}
                  selectedIndex={blinkingLedIndex}
                  activeEdge={activeEdge}
                  hint="Tap or click an LED to blink"
                  onSelectLed={(idx) => void handleBlinkSingleLed(idx)}
                />
              </div>

              <NumberStepper
                label="Right"
                value={layout.right}
                min={0}
                max={150}
                step={1}
                coarseStep={5}
                orientation="vertical"
                onChange={(v) => setLayout((prev) => ({ ...prev, right: v }))}
                onFocusChange={(f) =>
                  setActiveEdge((prev) => (f ? "right" : prev === "right" ? null : prev))
                }
              />
            </FocusGroup>

            <NumberStepper
              label="Bottom"
              sublabel={layout.gap_count > 0 ? `+${layout.gap_count} gap` : undefined}
              value={layout.bottom}
              min={0}
              max={200}
              step={1}
              coarseStep={5}
              orientation="horizontal"
              onChange={(v) => setLayout((prev) => ({ ...prev, bottom: v }))}
              onFocusChange={(f) =>
                setActiveEdge((prev) => (f ? "bottom" : prev === "bottom" ? null : prev))
              }
            />

            <div
              style={{
                fontSize: "11px",
                color: "rgba(255, 255, 255, 0.56)",
                textAlign: "center",
                lineHeight: 1.3,
              }}
            >
              ±1 with buttons · L1 / R1 for ±5 · Select count to type directly
            </div>
          </FocusGroup>
        </Row>

        <Row>
          <FocusGroup
            direction="row"
            className="hyperled-layout-split"
            style={{
              display: "flex",
              gap: "8px",
              width: "100%",
              flexWrap: "wrap",
            }}
          >
            <div ref={pickerTriggerRef} style={{ flex: "1 1 200px", display: "flex" }}>
              <Button
                variant="primary"
                onClick={() => setPickerOpen(true)}
                disabled={previewLeds.length === 0}
              >
                Full-Screen LED Picker
              </Button>
            </div>
            <Button
              onClick={() => void handleTestDirection()}
              disabled={!daemonRunning || previewLeds.length === 0}
            >
              {testingDirection
                ? "Stop LED #1 Test"
                : "Highlight LED #1 & Direction"}
            </Button>
            <Button
              onClick={handleToggleLivePreview}
              disabled={!daemonRunning}
            >
              {livePreview ? "Pause Live LED Colors" : "Show Live LED Colors"}
            </Button>
          </FocusGroup>
        </Row>
        {renderFeedbackRow("layout")}

        <Slider
          label="Bottom Stand Gap (Skipped Slots)"
          description="Empty LED slots skipped in the bottom center for your monitor stand"
          value={layout.gap_count}
          min={0}
          max={80}
          step={1}
          onChange={(v) => setLayout((prev) => ({ ...prev, gap_count: v }))}
        />

        <Row>
          <Dropdown
            label="First LED (#1) Position"
            description="Where your controller data wire enters the strip (facing front of screen)"
            options={START_POSITION_OPTIONS}
            selectedOption={layout.start_position}
            onChange={(opt) =>
              setLayout((prev) => ({
                ...prev,
                start_position: opt.data as LedLayoutStartPosition,
              }))
            }
          />
        </Row>

        <Row>
          <Dropdown
            label="Strip Direction (Facing Screen)"
            options={DIRECTION_OPTIONS}
            selectedOption={layout.direction}
            onChange={(opt) =>
              setLayout((prev) => ({
                ...prev,
                direction: opt.data as LedLayoutDirection,
              }))
            }
          />
        </Row>

        <Slider
          label="Start Index Fine Offset"
          description="Shift LED #1 forward or backward along the strip"
          value={layout.start_offset}
          min={-50}
          max={50}
          step={1}
          onChange={(v) => setLayout((prev) => ({ ...prev, start_offset: v }))}
        />

        <Row>
          <Toggle
            label="Include Corner Zones"
            description="Extend vertical side sampling zones into the screen corners"
            checked={layout.corner_leds}
            onChange={(v) => setLayout((prev) => ({ ...prev, corner_leds: v }))}
          />
        </Row>

        <Slider
          label="Horizontal Sampling Depth"
          value={layout.h_depth_pct}
          min={2}
          max={30}
          step={1}
          valueSuffix="%"
          onChange={(v) => setLayout((prev) => ({ ...prev, h_depth_pct: v }))}
        />
        <Slider
          label="Vertical Sampling Depth"
          value={layout.v_depth_pct}
          min={2}
          max={30}
          step={1}
          valueSuffix="%"
          onChange={(v) => setLayout((prev) => ({ ...prev, v_depth_pct: v }))}
        />
      </Section>

      {pickerOpen && (
        <LedPickerOverlay
          leds={previewLeds}
          direction={layout.direction}
          liveColors={liveColors}
          liveLedsEnabled={livePreview}
          liveVideoEnabled={liveVideo}
          liveVideoSrc={liveVideoSrc}
          liveVideoStatusText={liveVideoStatusText}
          blinkingIndex={blinkingLedIndex}
          onBlinkLed={(idx) => void handleBlinkSingleLed(idx)}
          onToggleLiveLeds={handlePickerToggleLiveLeds}
          onToggleLiveVideo={handlePickerToggleLiveVideo}
          onClose={closePicker}
        />
      )}
    </div>
  );
}
