/**
 * 8-row × 3-column RGB color calibration matrix rendered inside `ColorMatrixOverlay`.
 *
 * Maps HyperHDR's primary channels (Red, Green, Blue), secondary hues (Cyan,
 * Magenta, Yellow), and neutral endpoints (White, Black) to output RGB byte
 * tuples (0–255) for white-balance and tint correction.
 */
import { Focusable, TextField } from "@decky/ui";
import { ColorMatrixValues, RgbTuple } from "../../types";

/**
 * Controlled calibration grid where each color row is a horizontal `<Focusable>`
 * group with a live RGB swatch and three clamped 0–255 numeric inputs so
 * Steam Deck D-pad navigation moves cleanly across columns and rows.
 */
export function RgbCalibrationMatrix({
  values,
  classicConfig = false,
  disabled = false,
  onChange,
}: {
  values: ColorMatrixValues;
  classicConfig?: boolean;
  disabled?: boolean;
  onChange: (next: ColorMatrixValues) => void;
}) {
  // Clamp numeric input to a valid 8-bit channel value, preserving the previous
  // byte when the field is temporarily empty or non-numeric while editing.
  const clampByte = (raw: string, fallback: number) => {
    const n = Number(raw);
    if (!Number.isFinite(n)) return fallback;
    return Math.max(0, Math.min(255, Math.round(n)));
  };

  const allRows: {
    key: keyof ColorMatrixValues;
    label: string;
    accent: string;
    value: RgbTuple;
  }[] = [
    { key: "red", label: "Red", accent: "#ff6b6b", value: values.red },
    { key: "green", label: "Green", accent: "#69db7c", value: values.green },
    { key: "blue", label: "Blue", accent: "#4dabf7", value: values.blue },
    { key: "cyan", label: "Cyan", accent: "#3bc9db", value: values.cyan },
    {
      key: "magenta",
      label: "Magenta",
      accent: "#f783ac",
      value: values.magenta,
    },
    { key: "yellow", label: "Yellow", accent: "#ffd43b", value: values.yellow },
    { key: "white", label: "White", accent: "#f8f9fa", value: values.white },
    { key: "black", label: "Black", accent: "#adb5bd", value: values.black },
  ];

  // In HyperHDR v22 classic mode (`classic_config: true`), only primary RGB
  // channels are active; cyan/magenta/yellow/white/black are ICE-only.
  const rows = classicConfig ? allRows.slice(0, 3) : allRows;

  const columns: { label: string; color: string }[] = [
    { label: "R", color: "#ff6b6b" },
    { label: "G", color: "#69db7c" },
    { label: "B", color: "#4dabf7" },
  ];

  return (
    <div
      className="hyperled-rgb-matrix"
      style={{
        width: "100%",
        padding: "10px",
        borderRadius: "6px",
        backgroundColor: "rgba(0, 0, 0, 0.25)",
        border: "1px solid rgba(255, 255, 255, 0.08)",
        boxSizing: "border-box",
        opacity: disabled ? 0.5 : 1,
        pointerEvents: disabled ? "none" : "auto",
      }}
    >
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "88px repeat(3, minmax(0, 1fr))",
          gap: "6px",
          alignItems: "center",
          marginBottom: "6px",
          padding: "0 2px",
        }}
      >
        <span
          style={{
            fontSize: "11px",
            fontWeight: 600,
            opacity: 0.55,
            textTransform: "uppercase",
            letterSpacing: "0.04em",
          }}
        >
          Channel
        </span>
        {columns.map((col) => (
          <span
            key={col.label}
            style={{
              textAlign: "center",
              fontSize: "12px",
              fontWeight: 700,
              color: col.color,
            }}
          >
            {col.label}
          </span>
        ))}
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
        {rows.map((row) => (
          <Focusable
            key={row.key}
            style={{
              display: "grid",
              gridTemplateColumns: "88px repeat(3, minmax(0, 1fr))",
              gap: "6px",
              alignItems: "center",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "7px",
                minWidth: 0,
              }}
            >
              <span
                style={{
                  width: "12px",
                  height: "12px",
                  borderRadius: "3px",
                  flexShrink: 0,
                  backgroundColor: `rgb(${row.value[0]}, ${row.value[1]}, ${row.value[2]})`,
                  border: "1px solid rgba(255, 255, 255, 0.3)",
                }}
              />
              <span
                style={{
                  fontSize: "13px",
                  fontWeight: 600,
                  color: row.accent,
                }}
              >
                {row.label}
              </span>
            </div>

            {([0, 1, 2] as const).map((idx) => (
              <div key={idx} style={{ minWidth: 0 }}>
                <TextField
                  mustBeNumeric
                  disabled={disabled}
                  value={String(row.value[idx])}
                  onChange={(e) => {
                    const nextTuple: RgbTuple = [...row.value] as RgbTuple;
                    nextTuple[idx] = clampByte(e.target.value, row.value[idx]);
                    onChange({
                      ...values,
                      [row.key]: nextTuple,
                    });
                  }}
                />
              </div>
            ))}
          </Focusable>
        ))}
      </div>
    </div>
  );
}

