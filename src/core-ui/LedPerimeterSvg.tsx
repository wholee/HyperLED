/**
 * Interactive 2D SVG screen perimeter diagram for HyperHDR's `config.leds` array.
 *
 * Visualizes normalized `[0.0 .. 1.0]` sampling rectangles around a 16:9 screen
 * frame (front view, facing the display), highlights LED #1 with a gold badge,
 * draws a directional wiring path from `#1 -> #2 -> #3`, renders live RGB
 * strip colors when `liveColors` is supplied, and supports clicking any LED
 * zone to blink that physical LED on the strip.
 */
import { HyperhdrLedRect, LedLayoutDirection } from "./types";

export function LedPerimeterSvg({
  leds,
  direction = "cw",
  liveColors,
  selectedIndex = null,
  cursorIndex = null,
  hint,
  fullscreen = false,
  onSelectLed,
}: {
  leds: HyperhdrLedRect[];
  direction?: LedLayoutDirection;
  liveColors?: [number, number, number][];
  selectedIndex?: number | null;
  /** Controller / keyboard cursor position (drawn as a pulsing outline). */
  cursorIndex?: number | null;
  /** Overrides the default interaction hint shown in the center of the frame. */
  hint?: string;
  /** Edge-to-edge mode: no card chrome, SVG fills its parent, no center text. */
  fullscreen?: boolean;
  onSelectLed?: (index: number) => void;
}) {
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

  return (
    <div
      style={
        fullscreen
          ? { width: "100%", height: "100%", boxSizing: "border-box" }
          : {
              width: "100%",
              borderRadius: "8px",
              padding: "8px",
              backgroundColor: "rgba(10, 15, 22, 0.82)",
              border: "1px solid rgba(255, 255, 255, 0.12)",
              boxSizing: "border-box",
            }
      }
    >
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

        {/* Inner display area */}
        <rect
          x={padX}
          y={padY}
          width={scrW}
          height={scrH}
          rx={4}
          fill="rgba(26, 159, 255, 0.05)"
        />

        {/* Center watermark info */}
        {!fullscreen && (
        <>
        <text
          x={vbW / 2}
          y={vbH / 2 - 14}
          textAnchor="middle"
          fill="rgba(255, 255, 255, 0.78)"
          fontSize="13"
          fontWeight="700"
        >
          {leds.length} LEDs · Front View (Facing Screen)
        </text>
        <text
          x={vbW / 2}
          y={vbH / 2 + 5}
          textAnchor="middle"
          fill="rgba(191, 227, 255, 0.68)"
          fontSize="11"
        >
          {direction === "cw" ? "Clockwise (CW) from #1" : "Counter-Clockwise (CCW) from #1"}
        </text>
        </>
        )}
        {!fullscreen && (hint || onSelectLed) && (
          <text
            x={vbW / 2}
            y={vbH / 2 + 23}
            textAnchor="middle"
            fill="rgba(255, 213, 79, 0.78)"
            fontSize="9.5"
          >
            {hint ?? "Tap or click any LED zone to blink that physical LED"}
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

          let fill = "rgba(26, 159, 255, 0.22)";
          let stroke = "rgba(191, 227, 255, 0.45)";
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

          const showNumber =
            isSelected ||
            idx === cursorIndex ||
            isFirst ||
            idx === leds.length - 1 ||
            (leds.length <= 48 && idx % 2 === 0) ||
            (leds.length > 48 && idx % Math.ceil(leds.length / 16) === 0);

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
                  fontSize={leds.length > 100 ? "7" : "8"}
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
    </div>
  );
}
