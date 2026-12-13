/**
 * Full-screen, edge-to-edge LED picker for controller users.
 *
 * Opened from a button on the LED Hardware tab. While open it captures every
 * controller / keyboard input so focus can never get stuck on, or leak to, the
 * page behind it:
 *
 * - D-pad / left stick: move the cursor to the nearest LED in that direction
 * - L1 / R1: previous / next LED in wiring order
 * - A: blink the LED under the cursor
 * - X: turn on / off live LEDs
 * - Y: see the entire video as it is being streamed
 * - Hold B for 5 seconds: exit (a quick B press does nothing, so you can't
 *   drop out by accident)
 * - Touchscreen: tap an LED to blink it; tap "Close" in the corner to exit
 */
import { KeyboardEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { LedPerimeterSvg } from "./LedPerimeterSvg";
import {
  CaptureSurfaceProps,
  NavDirection,
  useHyperledPrimitives,
} from "./primitives";
import { HyperhdrLedRect, LedLayoutDirection } from "./types";

export const LED_PICKER_EXIT_HOLD_MS = 5000;

/** Screen aspect used for spatial navigation (matches the 16:9 diagram). */
const ASPECT_X = 16;
const ASPECT_Y = 9;

/**
 * Pick the LED whose center is the best match in `dir` from `fromIdx`.
 * Perpendicular drift is penalized so the D-pad follows the perimeter edge.
 */
export function findSpatialNeighbor(
  leds: HyperhdrLedRect[],
  fromIdx: number,
  dir: NavDirection
): number | null {
  const from = leds[fromIdx];
  if (!from) return null;
  const cx = (r: HyperhdrLedRect) => (r.hmin + r.hmax) * 0.5 * ASPECT_X;
  const cy = (r: HyperhdrLedRect) => (r.vmin + r.vmax) * 0.5 * ASPECT_Y;
  const fx = cx(from);
  const fy = cy(from);

  let best: number | null = null;
  let bestScore = Number.POSITIVE_INFINITY;
  leds.forEach((led, idx) => {
    if (idx === fromIdx) return;
    const dx = cx(led) - fx;
    const dy = cy(led) - fy;
    let primary: number;
    let perp: number;
    if (dir === "left") {
      primary = -dx;
      perp = Math.abs(dy);
    } else if (dir === "right") {
      primary = dx;
      perp = Math.abs(dy);
    } else if (dir === "up") {
      primary = -dy;
      perp = Math.abs(dx);
    } else {
      primary = dy;
      perp = Math.abs(dx);
    }
    if (primary <= 1e-4) return;
    const score = primary + perp * 2.5;
    if (score < bestScore) {
      bestScore = score;
      best = idx;
    }
  });
  return best;
}

/** Keyboard fallback when the platform adapter provides no `CaptureSurface`. */
function KeyboardCaptureSurface({
  children,
  onDirection,
  onActivate,
  onSecondary,
  onOptions,
  onBumper,
  onCancelDown,
  onCancelUp,
}: CaptureSurfaceProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const t = setTimeout(() => ref.current?.focus({ preventScroll: true }), 25);
    return () => clearTimeout(t);
  }, []);
  const dirs: Record<string, NavDirection> = {
    ArrowUp: "up",
    ArrowDown: "down",
    ArrowLeft: "left",
    ArrowRight: "right",
  };
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Tab") {
      e.preventDefault();
      return;
    }
    if (dirs[e.key]) {
      e.preventDefault();
      onDirection(dirs[e.key]);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (!e.repeat) onActivate();
    } else if (
      onSecondary &&
      !e.ctrlKey &&
      !e.metaKey &&
      !e.altKey &&
      (e.key === "x" || e.key === "X")
    ) {
      e.preventDefault();
      if (!e.repeat) onSecondary();
    } else if (
      onOptions &&
      !e.ctrlKey &&
      !e.metaKey &&
      !e.altKey &&
      (e.key === "y" || e.key === "Y")
    ) {
      e.preventDefault();
      if (!e.repeat) onOptions();
    } else if (e.key === "Escape" || e.key === "Backspace") {
      e.preventDefault();
      e.stopPropagation();
      if (!e.repeat) onCancelDown();
    } else if (onBumper && (e.key === "PageUp" || e.key === "PageDown")) {
      e.preventDefault();
      onBumper(e.key === "PageUp" ? -1 : 1);
    }
  };
  const onKeyUp = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape" || e.key === "Backspace") {
      e.preventDefault();
      e.stopPropagation();
      onCancelUp();
    }
  };
  return (
    <div
      ref={ref}
      tabIndex={0}
      role="application"
      aria-label="Full-screen LED picker"
      onKeyDown={onKeyDown}
      onKeyUp={onKeyUp}
      onBlur={onCancelUp}
      style={{ width: "100%", height: "100%", outline: "none" }}
    >
      {children}
    </div>
  );
}

export function LedPickerOverlay({
  leds,
  direction,
  liveColors,
  liveLedsEnabled = false,
  liveVideoEnabled = false,
  liveVideoSrc,
  liveVideoStatusText,
  blinkingIndex = null,
  onBlinkLed,
  onToggleLiveLeds,
  onToggleLiveVideo,
  onClose,
}: {
  leds: HyperhdrLedRect[];
  direction?: LedLayoutDirection;
  liveColors?: [number, number, number][];
  liveLedsEnabled?: boolean;
  liveVideoEnabled?: boolean;
  liveVideoSrc?: string;
  liveVideoStatusText?: string;
  blinkingIndex?: number | null;
  onBlinkLed: (index: number) => void;
  onToggleLiveLeds?: () => void;
  onToggleLiveVideo?: () => void;
  onClose: () => void;
}) {
  const primitives = useHyperledPrimitives();
  const Surface = primitives.CaptureSurface ?? KeyboardCaptureSurface;

  const [cursor, setCursor] = useState(0);
  const [holdStart, setHoldStart] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const rootRef = useRef<HTMLDivElement | null>(null);
  const [offset, setOffset] = useState({ left: 0, top: 0 });
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  // `position: fixed` is relative to the viewport unless an ancestor has a
  // transform (Steam's modal chrome may). Measure once and compensate so the
  // overlay is truly edge-to-edge either way.
  useLayoutEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (Math.abs(rect.left) > 0.5 || Math.abs(rect.top) > 0.5) {
      setOffset({ left: -rect.left, top: -rect.top });
    }
  }, []);

  useEffect(() => {
    if (cursor >= leds.length) setCursor(Math.max(0, leds.length - 1));
  }, [leds.length, cursor]);

  // Hold-B-to-exit timer.
  useEffect(() => {
    if (holdStart === null) return;
    const tick = setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (t - holdStart >= LED_PICKER_EXIT_HOLD_MS) {
        clearInterval(tick);
        onCloseRef.current();
      }
    }, 50);
    return () => clearInterval(tick);
  }, [holdStart]);

  const holdMs = holdStart === null ? 0 : Math.max(0, now - holdStart);
  const holdPct = Math.min(1, holdMs / LED_PICKER_EXIT_HOLD_MS);
  const holdSecondsLeft = Math.max(
    0,
    Math.ceil((LED_PICKER_EXIT_HOLD_MS - holdMs) / 1000)
  );

  const move = (dir: NavDirection) => {
    const next = findSpatialNeighbor(leds, cursor, dir);
    if (next !== null) setCursor(next);
  };

  const step = (delta: -1 | 1) => {
    if (leds.length === 0) return;
    setCursor((c) => (c + delta + leds.length) % leds.length);
  };

  const view = rootRef.current?.ownerDocument?.defaultView;
  const vw = view?.innerWidth;
  const vh = view?.innerHeight;

  return (
    <div
      ref={rootRef}
      style={{
        position: "fixed",
        left: offset.left,
        top: offset.top,
        width: vw ? `${vw}px` : "100vw",
        height: vh ? `${vh}px` : "100vh",
        zIndex: 5000,
        backgroundColor: "#05080c",
        pointerEvents: "auto",
        boxSizing: "border-box",
      }}
    >
      <Surface
        onDirection={move}
        onActivate={() => {
          if (leds.length > 0) onBlinkLed(cursor);
        }}
        onSecondary={onToggleLiveLeds}
        onOptions={onToggleLiveVideo}
        onBumper={step}
        onCancelDown={() => {
          const t = Date.now();
          setNow(t);
          setHoldStart((prev) => prev ?? t);
        }}
        onCancelUp={() => setHoldStart(null)}
      >
        <div
          style={{
            position: "relative",
            width: "100%",
            height: "100%",
            padding: "10px",
            boxSizing: "border-box",
          }}
        >
          <LedPerimeterSvg
            fullscreen
            leds={leds}
            direction={direction}
            liveColors={liveColors}
            liveVideoSrc={liveVideoEnabled ? liveVideoSrc : undefined}
            selectedIndex={blinkingIndex}
            cursorIndex={leds.length > 0 ? cursor : null}
            onSelectLed={(idx) => {
              setCursor(idx);
              onBlinkLed(idx);
            }}
          />

          {/* Compact unobtrusive HUD pill while live video is actively displayed */}
          {liveVideoEnabled && liveVideoSrc ? (
            <div
              style={{
                position: "absolute",
                left: "50%",
                bottom: "13%",
                transform: "translateX(-50%)",
                maxWidth: "min(680px, 84%)",
                padding: holdStart !== null ? "10px 18px" : "7px 16px",
                borderRadius: holdStart !== null ? "12px" : "999px",
                backgroundColor: "rgba(10, 15, 22, 0.72)",
                border: "1px solid rgba(255, 255, 255, 0.22)",
                color: "#ffffff",
                textAlign: "center",
                pointerEvents: "none",
                boxSizing: "border-box",
              }}
            >
              <div
                style={{
                  fontSize: "12.5px",
                  fontWeight: 600,
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                <b>
                  {leds.length > 0
                    ? `LED #${cursor + 1}/${leds.length}`
                    : "No LEDs"}
                </b>
                <span style={{ opacity: 0.45 }}>{"  ·  "}</span>
                <b>A</b> Blink
                {onToggleLiveLeds && (
                  <>
                    <span style={{ opacity: 0.45 }}>{"  ·  "}</span>
                    <b style={{ color: liveLedsEnabled ? "#81c784" : "#ffffff" }}>
                      X
                    </b>{" "}
                    <span style={{ color: liveLedsEnabled ? "#a5d6a7" : "#ffffff" }}>
                      Live LEDs: {liveLedsEnabled ? "On" : "Off"}
                    </span>
                  </>
                )}
                {onToggleLiveVideo && (
                  <>
                    <span style={{ opacity: 0.45 }}>{"  ·  "}</span>
                    <b style={{ color: "#80d8ff" }}>Y</b>{" "}
                    <span style={{ color: "#bfe3ff" }}>Hide Video</span>
                  </>
                )}
                <span style={{ opacity: 0.45 }}>{"  ·  "}</span>
                <b style={{ color: "#ffd54f" }}>Hold B</b>{" "}
                <span style={{ color: "#ffd54f" }}>Exit</span>
              </div>

              {holdStart !== null && (
                <div style={{ marginTop: "8px" }}>
                  <div style={{ fontSize: "13px", fontWeight: 700, marginBottom: "5px" }}>
                    Keep holding B — exiting in {holdSecondsLeft}s
                  </div>
                  <div
                    style={{
                      height: "7px",
                      borderRadius: "4px",
                      backgroundColor: "rgba(255, 255, 255, 0.18)",
                      overflow: "hidden",
                    }}
                  >
                    <div
                      style={{
                        width: `${(holdPct * 100).toFixed(1)}%`,
                        height: "100%",
                        backgroundColor: "#ffd54f",
                      }}
                    />
                  </div>
                </div>
              )}
            </div>
          ) : (
            /* Full instructions card in the middle of the display when video is hidden or waiting */
            <div
              style={{
                position: "absolute",
                left: "50%",
                top: "50%",
                transform: "translate(-50%, -50%)",
                width: "min(560px, 64%)",
                padding: "18px 22px",
                borderRadius: "12px",
                backgroundColor: "rgba(14, 20, 27, 0.9)",
                border: "1px solid rgba(255, 255, 255, 0.16)",
                color: "#ffffff",
                textAlign: "center",
                pointerEvents: "none",
                boxSizing: "border-box",
              }}
            >
              <div style={{ fontSize: "20px", fontWeight: 800, marginBottom: "4px" }}>
                {leds.length > 0
                  ? `LED #${cursor + 1} of ${leds.length}`
                  : "No LEDs in layout"}
              </div>
              <div style={{ fontSize: "12px", opacity: 0.65, marginBottom: "12px" }}>
                Front view (facing screen) ·{" "}
                {direction === "ccw" ? "Counter-clockwise" : "Clockwise"} from #1
              </div>

              {liveVideoEnabled && !liveVideoSrc && (
                <div
                  style={{
                    marginBottom: "12px",
                    padding: "7px 12px",
                    borderRadius: "6px",
                    backgroundColor: "rgba(26, 159, 255, 0.16)",
                    border: "1px solid rgba(26, 159, 255, 0.45)",
                    color: "#bfe3ff",
                    fontSize: "12.5px",
                    fontWeight: 600,
                  }}
                >
                  {liveVideoStatusText || "Waiting for live video stream..."}
                </div>
              )}

              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "auto 1fr",
                  gap: "6px 14px",
                  fontSize: "14px",
                  textAlign: "left",
                  margin: "0 auto",
                  maxWidth: "400px",
                }}
              >
                <b>D-pad</b>
                <span>Move between LEDs</span>
                <b>L1 / R1</b>
                <span>Previous / next LED in wiring order</span>
                <b>A</b>
                <span>Blink the selected physical LED</span>
                {onToggleLiveLeds && (
                  <>
                    <b style={{ color: liveLedsEnabled ? "#81c784" : "#ffffff" }}>X</b>
                    <span style={{ color: liveLedsEnabled ? "#a5d6a7" : "#ffffff" }}>
                      {liveLedsEnabled
                        ? "Live LEDs are on (press to turn off)"
                        : "Turn on live LEDs"}
                    </span>
                  </>
                )}
                {onToggleLiveVideo && (
                  <>
                    <b style={{ color: liveVideoEnabled ? "#80d8ff" : "#ffffff" }}>Y</b>
                    <span style={{ color: liveVideoEnabled ? "#bfe3ff" : "#ffffff" }}>
                      {liveVideoEnabled
                        ? "Live video enabled (press to hide)"
                        : "See entire video as it is being streamed"}
                    </span>
                  </>
                )}
                <b style={{ color: "#ffd54f" }}>Hold B</b>
                <span style={{ color: "#ffd54f" }}>
                  for {LED_PICKER_EXIT_HOLD_MS / 1000} seconds to exit
                </span>
              </div>

              {holdStart !== null && (
                <div style={{ marginTop: "14px" }}>
                  <div style={{ fontSize: "14px", fontWeight: 700, marginBottom: "6px" }}>
                    Keep holding B — exiting in {holdSecondsLeft}s
                  </div>
                  <div
                    style={{
                      height: "8px",
                      borderRadius: "4px",
                      backgroundColor: "rgba(255, 255, 255, 0.15)",
                      overflow: "hidden",
                    }}
                  >
                    <div
                      style={{
                        width: `${(holdPct * 100).toFixed(1)}%`,
                        height: "100%",
                        backgroundColor: "#ffd54f",
                      }}
                    />
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Touchscreen-only action pills (not controller focus stops) */}
          <div
            style={{
              position: "absolute",
              top: "14px",
              right: "14px",
              display: "flex",
              alignItems: "center",
              gap: "8px",
            }}
          >
            {onToggleLiveLeds && (
              <div
                role="button"
                aria-label="Toggle live LEDs"
                onClick={(e) => {
                  e.stopPropagation();
                  onToggleLiveLeds();
                }}
                style={{
                  padding: "8px 12px",
                  borderRadius: "6px",
                  backgroundColor: liveLedsEnabled
                    ? "rgba(102, 187, 106, 0.25)"
                    : "rgba(10, 15, 22, 0.65)",
                  border: liveLedsEnabled
                    ? "1px solid rgba(129, 199, 132, 0.65)"
                    : "1px solid rgba(255, 255, 255, 0.25)",
                  color: liveLedsEnabled ? "#c8e6c9" : "#ffffff",
                  fontSize: "12.5px",
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                X · Live LEDs {liveLedsEnabled ? "On" : "Off"}
              </div>
            )}
            {onToggleLiveVideo && (
              <div
                role="button"
                aria-label="Toggle live streamed video"
                onClick={(e) => {
                  e.stopPropagation();
                  onToggleLiveVideo();
                }}
                style={{
                  padding: "8px 12px",
                  borderRadius: "6px",
                  backgroundColor: liveVideoEnabled
                    ? "rgba(26, 159, 255, 0.28)"
                    : "rgba(10, 15, 22, 0.65)",
                  border: liveVideoEnabled
                    ? "1px solid rgba(128, 216, 255, 0.7)"
                    : "1px solid rgba(255, 255, 255, 0.25)",
                  color: liveVideoEnabled ? "#bfe3ff" : "#ffffff",
                  fontSize: "12.5px",
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                Y · Video {liveVideoEnabled ? "On" : "Off"}
              </div>
            )}
            <div
              role="button"
              aria-label="Close LED picker"
              onClick={(e) => {
                e.stopPropagation();
                onClose();
              }}
              style={{
                padding: "8px 16px",
                borderRadius: "6px",
                backgroundColor: "rgba(10, 15, 22, 0.72)",
                border: "1px solid rgba(255, 255, 255, 0.28)",
                color: "#ffffff",
                fontSize: "13px",
                fontWeight: 700,
                cursor: "pointer",
              }}
            >
              ✕ Close
            </div>
          </div>
        </div>
      </Surface>
    </div>
  );
}
