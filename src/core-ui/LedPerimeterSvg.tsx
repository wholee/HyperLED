/**
 * Interactive 2D SVG screen perimeter diagram for HyperHDR's `config.leds` array.
 *
 * Visualizes normalized `[0.0 .. 1.0]` sampling rectangles around a 16:9 screen
 * frame (front view, facing the display), highlights LED #1 with a gold badge,
 * draws a directional wiring path from `#1 -> #2 -> #3`, renders live RGB
 * strip colors when `liveColors` is supplied, and supports clicking any LED
 * zone to blink that physical LED on the strip.
 */
import { useState } from "react";
import { HyperhdrLedRect, LedLayoutDirection } from "./types";

let nextScreenClipSeq = 0;

export type LedPerimeterEdge = "top" | "bottom" | "left" | "right";

export function LedPerimeterSvg({
  leds,
  direction = "cw",
  liveColors,
  liveVideoSrc,
  selectedIndex = null,
  cursorIndex = null,
  activeEdge = null,
  hint,
  fullscreen = false,
  fillContainer = false,
  onSelectLed,
}: {
  leds: HyperhdrLedRect[];
  direction?: LedLayoutDirection;
  liveColors?: [number, number, number][];
  /** Optional `data:image/...` URI of the live streamed video frame drawn inside the display area. */
  liveVideoSrc?: string;
  selectedIndex?: number | null;
  /** Controller / keyboard cursor position (drawn as a pulsing outline). */
  cursorIndex?: number | null;
  /** Highlights the corresponding perimeter edge while its count control is focused. */
  activeEdge?: LedPerimeterEdge | null;
  /** Overrides the default interaction hint shown in the center of the frame. */
  hint?: string;
  /** Edge-to-edge mode: no card chrome, SVG fills its parent, no center text. */
  fullscreen?: boolean;
  /** When true, stretches to fill the parent container instead of capping at 320px. */
  fillContainer?: boolean;
  onSelectLed?: (index: number) => void;
}) {
  const [screenClipId] = useState(
    () => `hyperled-screen-clip-${++nextScreenClipSeq}`
  );
  const vbW = 480;
  const vbH = 276;
  const padX = 22;
  const padY = 20;
  const scrW = vbW - padX * 2;
  const scrH = vbH - padY * 2;

  const centers = leds.map((led) => ({
    cx: padX + ((led.hmin + led.hmax) * 0.5) * scrW,
    cy: padY + ((led.vmin + led.vmax) * 0.5) * scrH,
  }));

  const dirPoints =
    centers.length >= 2
      ? centers
          .slice(0, Math.min(5, centers.length))
          .map((p) => `${p.cx.toFixed(1)},${p.cy.toFixed(1)}`)
          .join(" ")
      : "";

  const svgElement = (
    <svg
      viewBox={`0 0 ${vbW} ${vbH}`}
      preserveAspectRatio="xMidYMid meet"
      style={{
        width: "100%",
        height: fullscreen ? "100%" : "auto",
        display: "block",
      }}
    >
      {/* Outer monitor bezel */}
      <rect
        x={padX - 4}
        y={padY - 4}
        width={scrW + 8}
        height={scrH + 8}
        rx={8}
        fill="#0b1017"
        stroke="rgba(255, 255, 255, 0.22)"
        strokeWidth={1.5}
      />

      {/* Focused edge highlight indicator */}
      {!fullscreen && activeEdge && (() => {
        const edgeInset = 10;
        const glowProps = {
          stroke: "#1a9fff",
          strokeLinecap: "round" as const,
          style: { pointerEvents: "none" as const },
        };
        const coords =
          activeEdge === "top"
            ? { x1: padX + edgeInset, y1: padY - 9, x2: padX + scrW - edgeInset, y2: padY - 9 }
            : activeEdge === "bottom"
              ? {
                  x1: padX + edgeInset,
                  y1: padY + scrH + 9,
                  x2: padX + scrW - edgeInset,
                  y2: padY + scrH + 9,
                }
              : activeEdge === "left"
                ? { x1: padX - 9, y1: padY + edgeInset, x2: padX - 9, y2: padY + scrH - edgeInset }
                : {
                    x1: padX + scrW + 9,
                    y1: padY + edgeInset,
                    x2: padX + scrW + 9,
                    y2: padY + scrH - edgeInset,
                  };
        return (
          <g>
            <line {...coords} {...glowProps} strokeWidth={8} opacity={0.28} />
            <line {...coords} {...glowProps} strokeWidth={3.5} opacity={0.95} />
          </g>
        );
      })()}

      {/* Inner display area */}
      <rect
        x={padX}
        y={padY}
        width={scrW}
        height={scrH}
        rx={4}
        fill={liveVideoSrc ? "#000000" : "rgba(26, 159, 255, 0.05)"}
      />

      {/* Live streamed video frame aligned 1:1 with normalized [0..1] LED sampling zones */}
      {liveVideoSrc && (
        <>
          <defs>
            <clipPath id={screenClipId}>
              <rect x={padX} y={padY} width={scrW} height={scrH} rx={4} />
            </clipPath>
          </defs>
          <image
            href={liveVideoSrc}
            x={padX}
            y={padY}
            width={scrW}
            height={scrH}
            preserveAspectRatio="none"
            clipPath={`url(#${screenClipId})`}
            style={{ pointerEvents: "none" }}
          />
        </>
      )}

      {/* Center watermark info */}
      {!fullscreen && (
        <>
          <text
            x={vbW / 2}
            y={vbH / 2 - 16}
            textAnchor="middle"
            fill="rgba(255, 255, 255, 0.84)"
            fontSize="16"
            fontWeight="700"
          >
            {leds.length} LEDs · Front View
          </text>
          <text
            x={vbW / 2}
            y={vbH / 2 + 5}
            textAnchor="middle"
            fill="rgba(191, 227, 255, 0.72)"
            fontSize="13"
          >
            {direction === "cw"
              ? "Clockwise (CW) from #1"
              : "Counter-Clockwise (CCW) from #1"}
          </text>
        </>
      )}
      {!fullscreen && (hint || onSelectLed) && (
        <text
          x={vbW / 2}
          y={vbH / 2 + 25}
          textAnchor="middle"
          fill="rgba(255, 213, 79, 0.82)"
          fontSize="11.5"
        >
          {hint ?? "Tap or click an LED zone to blink"}
        </text>
      )}

      {/* Sampling zone rectangles */}
      {leds.map((led, idx) => {
        const x = padX + led.hmin * scrW;
        const y = padY + led.vmin * scrH;
        const w = Math.max(2, (led.hmax - led.hmin) * scrW);
        const h = Math.max(2, (led.vmax - led.vmin) * scrH);
        const live = liveColors && liveColors[idx];
        const isSelected = selectedIndex === idx;
        const isFirst = idx === 0;
        const isTail = idx > 0 && idx <= 3;

        let fill = liveVideoSrc
          ? "rgba(26, 159, 255, 0.16)"
          : "rgba(26, 159, 255, 0.22)";
        let stroke = liveVideoSrc
          ? "rgba(191, 227, 255, 0.55)"
          : "rgba(191, 227, 255, 0.45)";
        if (isSelected) {
          fill = "rgba(255, 64, 129, 0.92)";
          stroke = "#ffffff";
        } else if (live) {
          fill = `rgba(${live[0]}, ${live[1]}, ${live[2]}, 0.85)`;
          stroke = "rgba(255, 255, 255, 0.55)";
        } else if (isFirst) {
          fill = "rgba(255, 213, 79, 0.88)";
          stroke = "#ffffff";
        } else if (isTail) {
          fill = "rgba(0, 215, 255, 0.55)";
          stroke = "#80d8ff";
        }

        const labelStride = fullscreen
          ? leds.length <= 48
            ? 2
            : Math.ceil(leds.length / 16)
          : Math.max(2, Math.ceil(leds.length / 10));
        const showNumber =
          isSelected ||
          idx === cursorIndex ||
          isFirst ||
          idx === leds.length - 1 ||
          idx % labelStride === 0;

        return (
          <g
            key={idx}
            onClick={
              onSelectLed
                ? (e) => {
                    e.stopPropagation();
                    onSelectLed(idx);
                  }
                : undefined
            }
            style={onSelectLed ? { cursor: "pointer" } : undefined}
          >
            <title>{`LED #${idx + 1} — Click to blink physical LED`}</title>
            <rect
              x={x}
              y={y}
              width={w}
              height={h}
              rx={1.5}
              fill={fill}
              stroke={stroke}
              strokeWidth={isSelected ? 2 : isFirst ? 1.6 : 0.8}
            />
            {showNumber && (
              <text
                x={x + w * 0.5}
                y={y + h * 0.5 + 3}
                textAnchor="middle"
                fill={isFirst && !isSelected ? "#0b1017" : "#ffffff"}
                fontSize={
                  fullscreen
                    ? leds.length > 100
                      ? "7"
                      : "8"
                    : isFirst || isSelected
                      ? "10"
                      : "8.5"
                }
                fontWeight={isFirst || isSelected ? "800" : "600"}
              >
                {idx + 1}
              </text>
            )}
          </g>
        );
      })}

      {/* Directional guide line from #1 -> #2 -> #3 -> #4 */}
      {dirPoints && (
        <polyline
          points={dirPoints}
          fill="none"
          stroke="#ffd54f"
          strokeWidth={2}
          strokeDasharray="3,2"
          opacity={0.9}
          style={{ pointerEvents: "none" }}
        />
      )}
      {/* Controller / keyboard cursor */}
      {cursorIndex !== null &&
        cursorIndex >= 0 &&
        cursorIndex < leds.length &&
        (() => {
          const led = leds[cursorIndex];
          const x = padX + led.hmin * scrW;
          const y = padY + led.vmin * scrH;
          const w = Math.max(2, (led.hmax - led.hmin) * scrW);
          const h = Math.max(2, (led.vmax - led.vmin) * scrH);
          const pad = 3;
          return (
            <rect
              x={x - pad}
              y={y - pad}
              width={w + pad * 2}
              height={h + pad * 2}
              rx={3}
              fill="none"
              stroke="#ffffff"
              strokeWidth={2.4}
              style={{ pointerEvents: "none" }}
            >
              <animate
                attributeName="stroke-opacity"
                values="1;0.35;1"
                dur="1.1s"
                repeatCount="indefinite"
              />
            </rect>
          );
        })()}
    </svg>
  );

  if (fullscreen) {
    return (
      <div style={{ width: "100%", height: "100%", boxSizing: "border-box" }}>
        {svgElement}
      </div>
    );
  }

  return (
    <div
      style={{
        width: "100%",
        maxWidth: fillContainer ? "100%" : "min(100%, 320px, 34vh)",
        borderRadius: "8px",
        padding: "6px",
        backgroundColor: "rgba(10, 15, 22, 0.82)",
        border: activeEdge
          ? "1px solid rgba(26, 159, 255, 0.35)"
          : "1px solid rgba(255, 255, 255, 0.12)",
        boxSizing: "border-box",
        transition: "border-color 0.15s ease",
      }}
    >
      {svgElement}
    </div>
  );
}
