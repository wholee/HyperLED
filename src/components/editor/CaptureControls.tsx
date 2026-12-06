/**
 * Bridge video-capture controls (`TargetFpsControl` and `CaptureResolutionField`)
 * shared across the Global Profile, Custom Game Profile, and Settings tabs.
 */
import { Field, Focusable, PanelSectionRow, TextField } from "@decky/ui";
import { SegmentButton } from "../common/Controls";
import { FPS_PRESETS, SEGMENT_TRACK_STYLE } from "../../constants";
import { usePluginConfigDraft } from "../../hooks/usePluginState";
import { isValidCustomFps } from "../../utils/normalize";

/**
 * Target capture FPS selector backed directly by the global plugin config draft
 * (`usePluginConfigDraft`), even when rendered inside the Global or Per-Game
 * profile tabs. Selecting a preset commits immediately; choosing "Custom"
 * reveals a numeric input that commits on blur or Enter.
 */
export function TargetFpsControl() {
  const { draft, draftRef, updateDraft, commitDraft } = usePluginConfigDraft();
  // Commit custom FPS when the user finishes editing (Enter triggers blur).
  const textCommitHandlers = {
    onBlur: () => void commitDraft(draftRef.current),
    onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) => {
      if (e.key === "Enter") {
        e.currentTarget.blur();
      }
    },
  };
  return (
    <>
      <PanelSectionRow>
        <div className="hyperled-transparent-field" style={{ width: "100%" }}>
          <Field
            label="Target FPS"
            description="Caps bridge capture rate to save GPU/CPU while Smoothing keeps LEDs fluid. If set above game FPS, it clamps to PipeWire's rate and only sends new frames as Gamescope delivers them (1 Hz keepalive when idle)."
            childrenLayout="below"
          >
            {/* Group segment buttons into binary display:contents wrappers (<=2 children per DOM node) so GabeCubeAura's top-bar fallback heuristic never mistakes this 6-button row for SteamOS's status icon bar and injects #gabecubeaura-weather-topbar between 20 and 30. */}
            <Focusable style={SEGMENT_TRACK_STYLE}>
              <div style={{ display: "contents" }}>
                <div style={{ display: "contents" }}>
                  {FPS_PRESETS.slice(0, 2).map((preset) => (
                    <SegmentButton
                      key={preset}
                      selected={draft.fps === preset}
                      onClick={() => updateDraft({ fps: preset }, true)}
                    >
                      {preset}
                    </SegmentButton>
                  ))}
                </div>
                <div style={{ display: "contents" }}>
                  {FPS_PRESETS.slice(2, 4).map((preset) => (
                    <SegmentButton
                      key={preset}
                      selected={draft.fps === preset}
                      onClick={() => updateDraft({ fps: preset }, true)}
                    >
                      {preset}
                    </SegmentButton>
                  ))}
                </div>
              </div>
              <div style={{ display: "contents" }}>
                {FPS_PRESETS.slice(4).map((preset) => (
                  <SegmentButton
                    key={preset}
                    selected={draft.fps === preset}
                    onClick={() => updateDraft({ fps: preset }, true)}
                  >
                    {preset}
                  </SegmentButton>
                ))}
                <SegmentButton
                  selected={draft.fps === "custom"}
                  onClick={() =>
                    updateDraft(
                      {
                        fps: "custom",
                        customFps:
                          draft.fps !== "custom" &&
                          !isValidCustomFps(draft.customFps)
                            ? String(draft.fps)
                            : draft.customFps,
                      },
                      true
                    )
                  }
                >
                  Custom
                </SegmentButton>
              </div>
            </Focusable>
          </Field>
        </div>
      </PanelSectionRow>

      {draft.fps === "custom" && (
        <PanelSectionRow>
          <TextField
            label="Custom FPS"
            mustBeNumeric
            value={draft.customFps}
            onChange={(e) => updateDraft({ customFps: e.target.value })}
            {...textCommitHandlers}
          />
        </PanelSectionRow>
      )}
    </>
  );
}

/**
 * Controlled width × height capture resolution row.
 *
 * Rendered in `SettingsTabContent` for a single global capture size by default,
 * or in `MasterSettingsTabContent` / `PerGameTabContent` when the hidden
 * "Enable per profile capture resolution" advanced option is enabled.
 */
export function CaptureResolutionField({
  width,
  height,
  onWidthChange,
  onHeightChange,
  onCommit,
}: {
  width: string;
  height: string;
  onWidthChange: (value: string) => void;
  onHeightChange: (value: string) => void;
  onCommit: () => void;
}) {
  const textCommitHandlers = {
    onBlur: onCommit,
    onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) => {
      if (e.key === "Enter") {
        e.currentTarget.blur();
      }
    },
  };

  return (
    <PanelSectionRow>
      <div className="hyperled-transparent-field" style={{ width: "100%" }}>
        <Field
          label="Capture Resolution"
          description="Frame size streamed to HyperHDR. Best set to match the number of LEDs in your setup (lower values reduce overhead)."
          childrenLayout="inline"
        >
          <Focusable
            style={{
              display: "flex",
              alignItems: "center",
              gap: "6px",
            }}
          >
            <div style={{ width: "74px" }}>
              <TextField
                mustBeNumeric
                placeholder="Width"
                value={width}
                onChange={(e) => onWidthChange(e.target.value)}
                {...textCommitHandlers}
              />
            </div>
            <div
              style={{
                fontSize: "13px",
                fontWeight: 600,
                opacity: 0.6,
                userSelect: "none",
              }}
            >
              ×
            </div>
            <div style={{ width: "74px" }}>
              <TextField
                mustBeNumeric
                placeholder="Height"
                value={height}
                onChange={(e) => onHeightChange(e.target.value)}
                {...textCommitHandlers}
              />
            </div>
          </Focusable>
        </Field>
      </div>
    </PanelSectionRow>
  );
}

