/**
 * Single-line label that stays static when it fits and smoothly scrolls
 * horizontally whenever its text exceeds the available container width.
 *
 * Supports two scrolling behaviors:
 * - `"loop"` (default): Continuous seamless marquee loop (`text` + gap + `text`)
 *   for persistent UI labels such as long game titles in tabs or the active
 *   profile readout.
 * - `"notification"`: Brief initial pause (`0.75s`), smooth pan across the exact
 *   overflow distance (`~58 px/s`) until the end of the message is fully in view,
 *   and an end hold (`1.35s`), reporting the required one-pass duration via
 *   `onOverflowDurationMs` so transient notifications never dismiss mid-scroll.
 */
import { CSSProperties, useEffect, useRef, useState } from "react";

const LOOP_MARQUEE_GAP_PX = 36;
const LOOP_MARQUEE_SPEED_PX_PER_SEC = 32;
const LOOP_MARQUEE_HOLD_RATIO = 0.24;

const NOTIFICATION_FADE_PX = 10;
const NOTIFICATION_SPEED_PX_PER_SEC = 58;
const NOTIFICATION_START_HOLD_SEC = 0.75;
const NOTIFICATION_END_HOLD_SEC = 1.35;
const NOTIFICATION_MIN_PAN_SEC = 1.3;

export function ScrollingLabel({
  text,
  fillContainer = true,
  variant = "loop",
  resetKey,
  textStyle,
  onOverflowDurationMs,
}: {
  text: string;
  fillContainer?: boolean;
  variant?: "loop" | "notification";
  resetKey?: string | number;
  textStyle?: CSSProperties;
  onOverflowDurationMs?: (durationMs: number) => void;
}) {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const trackRef = useRef<HTMLDivElement | null>(null);
  const measureRef = useRef<HTMLSpanElement | null>(null);
  const onOverflowDurationRef = useRef(onOverflowDurationMs);
  onOverflowDurationRef.current = onOverflowDurationMs;

  const [metrics, setMetrics] = useState<{
    forText: string;
    overflowing: boolean;
    overflowPx: number;
    textWidthPx: number;
  }>({ forText: text, overflowing: false, overflowPx: 0, textWidthPx: 0 });

  useEffect(() => {
    const viewportEl = viewportRef.current;
    const measureEl = measureRef.current;
    if (!viewportEl || !measureEl) return;

    const measure = () => {
      const vw = viewportEl.clientWidth;
      const tw = Math.ceil(measureEl.scrollWidth);
      if (vw <= 0 || tw <= 0) return;

      setMetrics((prev) => {
        const sameText = prev.forText === text;
        // Small hysteresis prevents 1-2px width fluctuations from toggling state.
        const nextOverflowing =
          sameText && prev.overflowing ? tw > vw - 1 : tw > vw + 1;
        const nextOverflowPx = nextOverflowing ? Math.max(1, tw - vw) : 0;
        if (
          sameText &&
          prev.overflowing === nextOverflowing &&
          Math.abs(prev.overflowPx - nextOverflowPx) <= 1 &&
          Math.abs(prev.textWidthPx - tw) <= 1
        ) {
          return prev;
        }
        return {
          forText: text,
          overflowing: nextOverflowing,
          overflowPx: nextOverflowPx,
          textWidthPx: tw,
        };
      });
    };

    measure();

    const win = viewportEl.ownerDocument.defaultView;
    const ObserverCtor = win?.ResizeObserver ?? ResizeObserver;
    if (typeof ObserverCtor === "undefined") return;

    const observer = new ObserverCtor(() => {
      measure();
    });
    observer.observe(viewportEl);
    observer.observe(measureEl);

    return () => {
      observer.disconnect();
    };
  }, [text, resetKey]);

  const activeOverflow =
    metrics.forText === text && metrics.overflowing && metrics.overflowPx > 0;

  // Compute animation parameters for the active variant.
  const isNotification = variant === "notification";
  const panPx = activeOverflow
    ? isNotification
      ? metrics.overflowPx + NOTIFICATION_FADE_PX
      : metrics.textWidthPx + LOOP_MARQUEE_GAP_PX
    : 0;

  const panSeconds = activeOverflow
    ? isNotification
      ? Math.max(NOTIFICATION_MIN_PAN_SEC, panPx / NOTIFICATION_SPEED_PX_PER_SEC)
      : Math.max(3.5, panPx / LOOP_MARQUEE_SPEED_PX_PER_SEC)
    : 0;

  const cycleSeconds = activeOverflow
    ? isNotification
      ? NOTIFICATION_START_HOLD_SEC + panSeconds + NOTIFICATION_END_HOLD_SEC
      : panSeconds / (1 - LOOP_MARQUEE_HOLD_RATIO)
    : 0;

  const cycleDurationMs = Math.ceil(cycleSeconds * 1000);

  // Notify the banner store when an overflowing notification needs extra time
  // so it never auto-dismisses before scrolling reaches the end of the text.
  useEffect(() => {
    if (!isNotification || !activeOverflow || cycleDurationMs <= 0) return;
    onOverflowDurationRef.current?.(cycleDurationMs);
  }, [isNotification, activeOverflow, cycleDurationMs, text, resetKey]);

  // Drive smooth GPU-composited scrolling via Web Animations API so fixed-second
  // start/end pauses work across all Decky React roots without external CSS rules.
  useEffect(() => {
    const trackEl = trackRef.current;
    if (!trackEl) return;
    trackEl.style.transform = "translate3d(0, 0, 0)";
    if (!activeOverflow || panPx <= 0 || cycleDurationMs <= 0) return;
    if (typeof trackEl.animate !== "function") return;

    const keyframes: Keyframe[] = isNotification
      ? [
          { transform: "translate3d(0, 0, 0)", offset: 0 },
          {
            transform: "translate3d(0, 0, 0)",
            offset: Number((NOTIFICATION_START_HOLD_SEC / cycleSeconds).toFixed(4)),
          },
          {
            transform: `translate3d(-${panPx}px, 0, 0)`,
            offset: Number(
              ((NOTIFICATION_START_HOLD_SEC + panSeconds) / cycleSeconds).toFixed(4)
            ),
          },
          { transform: `translate3d(-${panPx}px, 0, 0)`, offset: 1 },
        ]
      : [
          { transform: "translate3d(0, 0, 0)", offset: 0 },
          { transform: "translate3d(0, 0, 0)", offset: LOOP_MARQUEE_HOLD_RATIO },
          { transform: `translate3d(-${panPx}px, 0, 0)`, offset: 1 },
        ];

    const anim = trackEl.animate(keyframes, {
      duration: cycleDurationMs,
      iterations: Infinity,
      easing: "linear",
    });

    return () => {
      anim.cancel();
      trackEl.style.transform = "translate3d(0, 0, 0)";
    };
  }, [
    activeOverflow,
    cycleDurationMs,
    cycleSeconds,
    isNotification,
    panPx,
    panSeconds,
    resetKey,
    text,
  ]);

  const fadePx = isNotification ? NOTIFICATION_FADE_PX : 14;
  const resolvedTextStyle: CSSProperties = {
    display: "inline-block",
    flexShrink: 0,
    whiteSpace: "nowrap",
    ...textStyle,
  };

  return (
    <div
      ref={viewportRef}
      style={{
        display: "flex",
        alignItems: "center",
        alignSelf: "stretch",
        flex: fillContainer ? "1 1 0%" : "0 1 auto",
        minWidth: 0,
        maxWidth: "100%",
        overflow: "hidden",
        whiteSpace: "nowrap",
        fontSize: textStyle?.fontSize ?? "inherit",
        lineHeight: textStyle?.lineHeight ?? "inherit",
        ...(activeOverflow
          ? {
              maskImage: `linear-gradient(to right, #000 calc(100% - ${fadePx}px), transparent 100%)`,
              WebkitMaskImage: `linear-gradient(to right, #000 calc(100% - ${fadePx}px), transparent 100%)`,
            }
          : undefined),
      }}
    >
      <div
        ref={trackRef}
        key={`${text}-${String(resetKey ?? "")}`}
        style={{
          display: "inline-flex",
          alignItems: "center",
          flexShrink: 0,
          whiteSpace: "nowrap",
          lineHeight: "inherit",
          willChange: activeOverflow ? "transform" : "auto",
        }}
      >
        <span ref={measureRef} style={resolvedTextStyle}>
          {text}
        </span>
        {activeOverflow && !isNotification && (
          <span
            aria-hidden="true"
            style={{
              ...resolvedTextStyle,
              paddingLeft: `${LOOP_MARQUEE_GAP_PX}px`,
            }}
          >
            {text}
          </span>
        )}
      </div>
    </div>
  );
}
