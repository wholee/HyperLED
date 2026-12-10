/**
 * Shared visual pipeline settings editor for HyperHDR profiles.
 *
 * Used by both `MasterSettingsTabContent` (Global profile) and
 * `PerGameTabContent` (Custom Game profile) to edit HyperHDR's three visual
 * subsystems:
 * 1. **Color Calibration**: LED area assignment, sparse processing, Infinite
 *    Color Engine (ICE) vs. legacy mode, color temperature, 8-row RGB matrix,
 *    gamma, luminance/saturation gain, minimum backlight floor, and power cap.
 * 2. **Smoothing**: Interpolator selection and algorithm-specific parameters
 *    (smoothing factor, spring stiffness/damping, YUV luminance rate limit).
 * 3. **Blackbar Detection**: Letterbox/pillarbox scan mode, luminance threshold,
 *    lock/timeout/inconsistency frame counts, and edge blur trimming.
 *
 * Purely controlled: every edit emits an immutable config object to the parent
 * tab, which debounces saving to disk and live-applying to HyperHDR.
 */
import { useContext, useRef, useState } from "react";
import { DialogButton, Field, PanelSection, PanelSectionRow, ToggleField } from "@decky/ui";
import { FaPalette } from "react-icons/fa";
import { HyperledDropdown, InlineSliderRow } from "../common/Controls";
import { ColorMatrixOverlayContext } from "../common/OverlayContexts";
import { BLACKBORDER_MODE_OPTIONS, DEFAULT_CHANNEL, MAPPING_OPTIONS, SMOOTHING_TYPE_OPTIONS, TEMPERATURE_OPTIONS, withAutorestartNote } from "../../constants";
import { ChannelAdjustment, HyperhdrBlackborderConfig, HyperhdrColorConfig, HyperhdrSmoothingConfig, RgbTuple, SmoothingInterpolatorType } from "../../types";
import { normalizeTemperatureSetting } from "../../utils/normalize";

/**
 * Controlled form for HyperHDR's `color`, `smoothing`, and `blackborderdetector`
 * configuration sections. When `showAutorestartNote` is true (upstream "normal"
 * HyperHDR build), descriptions note which settings trigger an automatic
 * HyperHDR restart to take effect.
 */
export function HyperhdrVisualSettingsEditor({
  color,
  smoothing,
  blackborder,
  disabled = false,
  showAutorestartNote = false,
  onChangeColor,
  onChangeSmoothing,
  onChangeBlackborder,
}: {
  color: HyperhdrColorConfig;
  smoothing: HyperhdrSmoothingConfig;
  blackborder: HyperhdrBlackborderConfig;
  disabled?: boolean;
  showAutorestartNote?: boolean;
  onChangeColor: (next: HyperhdrColorConfig) => void;
  onChangeSmoothing: (next: HyperhdrSmoothingConfig) => void;
  onChangeBlackborder: (next: HyperhdrBlackborderConfig) => void;
}) {
  const openColorMatrixPopup = useContext(ColorMatrixOverlayContext);
  const matrixBtnWrapRef = useRef<HTMLDivElement | null>(null);
  const [matrixBtnFocused, setMatrixBtnFocused] = useState(false);

  // HyperHDR stores color adjustments per LED group in `channelAdjustment[]`.
  // HyperLED edits the primary channel (`[0]`) while preserving any additional
  // entries in `[1..]`.
  const channel = color.channelAdjustment[0] ?? DEFAULT_CHANNEL;
  // HyperHDR's Infinite Color Engine (ICE) is active when `classic_config` is false.
  const iceEnabled = !Boolean(channel.classic_config);

  const updateChannel = (patch: Partial<ChannelAdjustment>) => {
    const updatedFirst: ChannelAdjustment = { ...channel, ...patch };
    onChangeColor({
      ...color,
      channelAdjustment: [updatedFirst, ...color.channelAdjustment.slice(1)],
    });
  };

  /**
   * Opens the in-modal `ColorMatrixOverlay` with defensive copies of the 8 RGB
   * tuples, wiring live edits back into `channelAdjustment[0]` and passing the
   * button DOM node for focus restoration on close.
   */
  const handleOpenColorMatrixPopup = () => {
    if (disabled || !openColorMatrixPopup) return;
    const triggerEl = matrixBtnWrapRef.current?.querySelector("button") ?? null;
    openColorMatrixPopup({
      initialValues: {
        red: [...channel.red] as RgbTuple,
        green: [...channel.green] as RgbTuple,
        blue: [...channel.blue] as RgbTuple,
        cyan: [...channel.cyan] as RgbTuple,
        magenta: [...channel.magenta] as RgbTuple,
        yellow: [...channel.yellow] as RgbTuple,
        white: [...channel.white] as RgbTuple,
        black: [...channel.black] as RgbTuple,
      },
      classicConfig: !iceEnabled,
      onChange: (next) => {
        updateChannel({
          red: next.red,
          green: next.green,
          blue: next.blue,
          cyan: next.cyan,
          magenta: next.magenta,
          yellow: next.yellow,
          white: next.white,
          black: next.black,
        });
      },
      triggerEl,
    });
  };

  return (
    <div
      style={{
        opacity: disabled ? 0.55 : 1,
        pointerEvents: disabled ? "none" : "auto",
      }}
    >
      <PanelSection title="Color Calibration">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <Field
              label="LED Area Assignment"
              description="Selects how HyperHDR averages screen regions into LED zone colors"
            >
              <HyperledDropdown
                label="LED Area Assignment"
                disabled={disabled}
                rgOptions={MAPPING_OPTIONS}
                selectedOption={color.imageToLedMappingType}
                onChange={(opt) =>
                  onChangeColor({
                    ...color,
                    imageToLedMappingType: String(opt.data),
                  })
                }
              />
            </Field>
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              disabled={disabled}
              label="Sparse Processing"
              description={withAutorestartNote(
                "Sample fewer pixels across frames to reduce CPU load on high-res or high-FPS captures.",
                showAutorestartNote
              )}
              checked={Boolean(color.sparse_processing)}
              onChange={(v) =>
                onChangeColor({ ...color, sparse_processing: v })
              }
            />
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              disabled={disabled}
              label="Colored Backlight"
              description="Tint the minimum backlight floor using active frame colors rather than neutral output"
              checked={Boolean(channel.backlightColored)}
              onChange={(v) => updateChannel({ backlightColored: v })}
            />
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <Field
              label="Temperature"
              description="Applies a color temperature preset to shift overall warmth or coolness"
            >
              <HyperledDropdown
                label="Temperature"
                disabled={disabled}
                rgOptions={TEMPERATURE_OPTIONS}
                selectedOption={normalizeTemperatureSetting(
                  channel.temperatureSetting
                )}
                onChange={(opt) =>
                  updateChannel({
                    temperatureSetting: normalizeTemperatureSetting(opt.data),
                  })
                }
              />
            </Field>
          </div>
        </PanelSectionRow>

        {normalizeTemperatureSetting(channel.temperatureSetting) ===
          "custom" && (
          <>
            <InlineSliderRow
              disabled={disabled}
              label="Temperature — Red"
              description="Custom red channel temperature multiplier"
              value={Number(channel.temperatureRed ?? 1)}
              min={0}
              max={1}
              step={0.01}
              decimals={2}
              onChange={(v) =>
                updateChannel({ temperatureRed: Number(v.toFixed(2)) })
              }
            />
            <InlineSliderRow
              disabled={disabled}
              label="Temperature — Green"
              description="Custom green channel temperature multiplier"
              value={Number(channel.temperatureGreen ?? 1)}
              min={0}
              max={1}
              step={0.01}
              decimals={2}
              onChange={(v) =>
                updateChannel({ temperatureGreen: Number(v.toFixed(2)) })
              }
            />
            <InlineSliderRow
              disabled={disabled}
              label="Temperature — Blue"
              description="Custom blue channel temperature multiplier"
              value={Number(channel.temperatureBlue ?? 1)}
              min={0}
              max={1}
              step={0.01}
              decimals={2}
              onChange={(v) =>
                updateChannel({ temperatureBlue: Number(v.toFixed(2)) })
              }
            />
          </>
        )}

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              disabled={disabled}
              label="Infinite Color Engine"
              description="Uses HyperHDR's floating-point linear sRGB pipeline instead of legacy color processing"
              checked={iceEnabled}
              onChange={(v) => updateChannel({ classic_config: !v })}
            />
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <Field
              label="Color Calibration Matrix"
              description={
                iceEnabled
                  ? "8-color matrix (Infinite Color Engine on): maps primary, secondary, white, and black channels to output RGB values"
                  : "3-color matrix (Infinite Color Engine off): maps primary Red, Green, and Blue channels to output RGB values"
              }
            >
              <div
                ref={matrixBtnWrapRef}
                style={{ display: "flex" }}
                onFocusCapture={() => setMatrixBtnFocused(true)}
                onBlurCapture={() => setMatrixBtnFocused(false)}
              >
                <DialogButton
                  className={`hyperled-action-btn${
                    matrixBtnFocused && !disabled ? " hyperled-focused" : ""
                  }`}
                  disabled={disabled || !openColorMatrixPopup}
                  onClick={handleOpenColorMatrixPopup}
                  style={{
                    width: "auto",
                    height: "38px",
                    margin: 0,
                    padding: "0 14px",
                    fontSize: "13px",
                    fontWeight: matrixBtnFocused && !disabled ? 700 : 600,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: "8px",
                    whiteSpace: "nowrap",
                  }}
                >
                  <FaPalette />
                  <span>Edit Color Matrix</span>
                </DialogButton>
              </div>
            </Field>
          </div>
        </PanelSectionRow>

        <InlineSliderRow
          disabled={disabled}
          label="Scale Color"
          description="Scales overall LED output intensity relative to full output"
          value={Number(channel.scaleOutput ?? 1)}
          min={0}
          max={2}
          step={0.01}
          decimals={2}
          onChange={(v) =>
            updateChannel({ scaleOutput: Number(v.toFixed(2)) })
          }
        />

        <InlineSliderRow
          disabled={disabled}
          label="User Gamma"
          description="Shapes the brightness response curve across dark and bright tones"
          value={Number(channel.gamma ?? 1.5)}
          min={0.1}
          max={5.0}
          step={0.05}
          decimals={2}
          onChange={(v) => updateChannel({ gamma: Number(v.toFixed(2)) })}
        />

        <InlineSliderRow
          disabled={disabled}
          label="Brightness / Luminance"
          description="Adjusts overall output brightness gain across channels"
          value={Number(channel.luminanceGain ?? 1)}
          min={0}
          max={10}
          step={0.05}
          decimals={2}
          onChange={(v) =>
            updateChannel({ luminanceGain: Number(v.toFixed(2)) })
          }
        />

        <InlineSliderRow
          disabled={disabled}
          label="Saturation"
          description="Boosts or reduces color vividness; lower values shift toward neutral"
          value={Number(channel.saturationGain ?? 1)}
          min={0}
          max={10}
          step={0.05}
          decimals={2}
          onChange={(v) =>
            updateChannel({ saturationGain: Number(v.toFixed(2)) })
          }
        />

        {/* Display as 0–100% (100 steps) while storing HyperHDR's 0.0–1.0 backlightThreshold. */}
        <InlineSliderRow
          disabled={disabled}
          label="Minimum Backlight Level"
          description="Keeps a subtle minimum LED glow on dark scenes to prevent black-to-on snap"
          value={(() => {
            const raw = Number(channel.backlightThreshold ?? 0);
            const pct = Math.round(raw * 100);
            return raw > 0 && pct === 0 ? 1 : pct;
          })()}
          min={0}
          max={100}
          step={1}
          valueSuffix="%"
          onChange={(v) =>
            updateChannel({
              backlightThreshold: Number((v / 100).toFixed(2)),
            })
          }
        />

        {/* Display as 0–100% while storing HyperHDR's 0.0–1.0 powerLimit. */}
        <InlineSliderRow
          disabled={disabled}
          label="Limit Power Output"
          description="Caps maximum LED output scale to stay within power or thermal limits"
          value={Math.round(Number(channel.powerLimit ?? 1) * 100)}
          min={0}
          max={100}
          step={1}
          valueSuffix="%"
          onChange={(v) =>
            updateChannel({ powerLimit: Number((v / 100).toFixed(2)) })
          }
        />
      </PanelSection>

      <PanelSection title="Smoothing">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              disabled={disabled}
              label="Enable Smoothing"
              description="Interpolate transitions between LED frames to reduce flicker"
              checked={Boolean(smoothing.enable)}
              onChange={(v) => onChangeSmoothing({ ...smoothing, enable: v })}
            />
          </div>
        </PanelSectionRow>

        {smoothing.enable && (
          <>
            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <Field
                  label="Smoothing Type"
                  description={withAutorestartNote(
                    "Interpolation algorithm used to transition LED colors between frames.",
                    showAutorestartNote
                  )}
                >
                  <HyperledDropdown
                    label="Smoothing Type"
                    disabled={disabled}
                    rgOptions={SMOOTHING_TYPE_OPTIONS}
                    selectedOption={smoothing.type}
                    onChange={(opt) =>
                      onChangeSmoothing({
                        ...smoothing,
                        type: opt.data as SmoothingInterpolatorType,
                      })
                    }
                  />
                </Field>
              </div>
            </PanelSectionRow>

            <InlineSliderRow
              disabled={disabled}
              label="Smoothing Time (ms)"
              description="Transition duration between color updates"
              value={smoothing.time_ms}
              min={25}
              max={5000}
              step={25}
              onChange={(v) =>
                onChangeSmoothing({ ...smoothing, time_ms: Math.round(v) })
              }
            />

            <InlineSliderRow
              disabled={disabled}
              label="Update Frequency (Hz)"
              description={withAutorestartNote(
                "Output refresh rate of the smoothing engine.",
                showAutorestartNote
              )}
              value={smoothing.updateFrequency}
              min={20}
              max={200}
              step={5}
              onChange={(v) =>
                onChangeSmoothing({ ...smoothing, updateFrequency: v })
              }
            />

            {/* Interpolator-specific tuning knobs: only shown for algorithms that read them. */}
            {[
              "YuvInterpolator",
              "RgbInterpolator",
              "HybridRgbInterpolator",
            ].includes(smoothing.type) && (
              <InlineSliderRow
                disabled={disabled}
                label="Smoothing Factor"
                description={withAutorestartNote(
                  "Controls damping/blend weight in supported interpolators.",
                  showAutorestartNote
                )}
                value={smoothing.smoothingFactor}
                min={0}
                max={1}
                step={0.05}
                decimals={2}
                onChange={(v) =>
                  onChangeSmoothing({
                    ...smoothing,
                    smoothingFactor: Number(v.toFixed(2)),
                  })
                }
              />
            )}

            {["HybridInterpolator", "HybridRgbInterpolator"].includes(
              smoothing.type
            ) && (
              <>
                <InlineSliderRow
                  disabled={disabled}
                  label="Stiffness"
                  description={withAutorestartNote(
                    "Spring pull strength toward target colors; higher values react faster.",
                    showAutorestartNote
                  )}
                  value={smoothing.stiffness}
                  min={0}
                  max={1000}
                  step={10}
                  onChange={(v) =>
                    onChangeSmoothing({
                      ...smoothing,
                      stiffness: Math.round(v),
                    })
                  }
                />

                <InlineSliderRow
                  disabled={disabled}
                  label="Damping"
                  description={withAutorestartNote(
                    "Resistance against oscillation; higher values reduce bounce or overshoot.",
                    showAutorestartNote
                  )}
                  value={smoothing.damping}
                  min={0}
                  max={1000}
                  step={2}
                  onChange={(v) =>
                    onChangeSmoothing({
                      ...smoothing,
                      damping: Math.round(v),
                    })
                  }
                />
              </>
            )}

            {["YuvInterpolator", "HybridInterpolator"].includes(
              smoothing.type
            ) && (
              <InlineSliderRow
                disabled={disabled}
                label="Y Limit"
                description={withAutorestartNote(
                  "Limits luminance (Y) change rate in YUV/Hybrid smoothing modes.",
                  showAutorestartNote
                )}
                value={smoothing.y_limit}
                min={0}
                max={1}
                step={0.01}
                decimals={2}
                onChange={(v) =>
                  onChangeSmoothing({
                    ...smoothing,
                    y_limit: Number(v.toFixed(2)),
                  })
                }
              />
            )}

            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <ToggleField
                  disabled={disabled}
                  label="Anti-Flickering Filter"
                  description={withAutorestartNote(
                    "Reduces quantization jitter on 8-bit-per-channel LED drivers.",
                    showAutorestartNote
                  )}
                  checked={Boolean(smoothing.antiFlickeringFilter)}
                  onChange={(v) =>
                    onChangeSmoothing({ ...smoothing, antiFlickeringFilter: v })
                  }
                />
              </div>
            </PanelSectionRow>

            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <ToggleField
                  disabled={disabled}
                  label="Continuous Output"
                  description={withAutorestartNote(
                    "Keep sending smoothed frames when incoming colors pause.",
                    showAutorestartNote
                  )}
                  checked={Boolean(smoothing.continuousOutput)}
                  onChange={(v) =>
                    onChangeSmoothing({ ...smoothing, continuousOutput: v })
                  }
                />
              </div>
            </PanelSectionRow>
          </>
        )}
      </PanelSection>

      <PanelSection title="Blackbar Detection">
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              disabled={disabled}
              label="Enable Blackbar Detection"
              description="Automatically crop letterbox and pillarbox bars"
              checked={Boolean(blackborder.enable)}
              onChange={(v) =>
                onChangeBlackborder({ ...blackborder, enable: v })
              }
            />
          </div>
        </PanelSectionRow>

        {blackborder.enable && (
          <>
            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <Field
                  label="Detection Mode"
                  description={withAutorestartNote(
                    "Scan strategy for finding black bars while avoiding HUD or subtitle false triggers.",
                    showAutorestartNote
                  )}
                >
                  <HyperledDropdown
                    label="Detection Mode"
                    disabled={disabled}
                    rgOptions={BLACKBORDER_MODE_OPTIONS}
                    selectedOption={blackborder.mode}
                    onChange={(opt) =>
                      onChangeBlackborder({
                        ...blackborder,
                        mode: String(opt.data),
                      })
                    }
                  />
                </Field>
              </div>
            </PanelSectionRow>

            <InlineSliderRow
              disabled={disabled}
              label="Luminance Threshold (%)"
              description={withAutorestartNote(
                "Pixels darker than this value count as black border.",
                showAutorestartNote
              )}
              value={blackborder.threshold}
              min={0}
              max={100}
              step={1}
              onChange={(v) =>
                onChangeBlackborder({ ...blackborder, threshold: v })
              }
            />

            <InlineSliderRow
              disabled={disabled}
              label="Border Lock Frames"
              description={withAutorestartNote(
                "Consistent frames required before locking detected bars.",
                showAutorestartNote
              )}
              value={blackborder.borderFrameCnt}
              min={0}
              max={300}
              step={5}
              onChange={(v) =>
                onChangeBlackborder({ ...blackborder, borderFrameCnt: v })
              }
            />

            <InlineSliderRow
              disabled={disabled}
              label="Unknown Frame Timeout"
              description={withAutorestartNote(
                "Frames before resetting an uncertain border state.",
                showAutorestartNote
              )}
              value={blackborder.unknownFrameCnt}
              min={0}
              max={3000}
              step={50}
              onChange={(v) =>
                onChangeBlackborder({ ...blackborder, unknownFrameCnt: v })
              }
            />

            <InlineSliderRow
              disabled={disabled}
              label="Max Inconsistent Frames"
              description={withAutorestartNote(
                "Tolerated outlier frames before border detection unlocks.",
                showAutorestartNote
              )}
              value={blackborder.maxInconsistentCnt}
              min={0}
              max={100}
              step={1}
              onChange={(v) =>
                onChangeBlackborder({
                  ...blackborder,
                  maxInconsistentCnt: v,
                })
              }
            />

            <InlineSliderRow
              disabled={disabled}
              label="Edge Blur Removal (px)"
              description={withAutorestartNote(
                "Trims extra edge pixels to remove anti-aliased bleed around black bars.",
                showAutorestartNote
              )}
              value={blackborder.blurRemoveCnt}
              min={0}
              max={20}
              step={1}
              onChange={(v) =>
                onChangeBlackborder({ ...blackborder, blurRemoveCnt: v })
              }
            />
          </>
        )}
      </PanelSection>
    </div>
  );
}

