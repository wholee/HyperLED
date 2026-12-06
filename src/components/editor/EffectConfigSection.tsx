/**
 * Shared HyperHDR effect / solid-color configuration section.
 *
 * Reused in two places:
 * - **Background Effect** (`MasterSettingsTabContent` & `PerGameTabContent`):
 *   per-profile fallback or static/animated effect that pauses Gamescope capture.
 * - **Startup Effect** (`SettingsTabContent`, with `showDuration={true}`):
 *   global HyperHDR boot animation shared across all profiles.
 */
import { Field, PanelSection, PanelSectionRow, ToggleField } from "@decky/ui";
import { HyperledDropdown, InlineSliderRow } from "../common/Controls";
import { EffectValue } from "../../types";

/**
 * Renders an enable toggle, an effect/solid-color dropdown, conditional RGB
 * sliders when solid color is selected, and an optional startup duration slider.
 */
export function EffectConfigSection({
  title,
  enableLabel,
  enableDescription,
  effectLabel,
  effectDescription,
  value,
  effectOptions,
  showDuration = false,
  disabled = false,
  onChange,
}: {
  title: string;
  enableLabel: string;
  enableDescription: string;
  effectLabel: string;
  effectDescription: string;
  value: EffectValue;
  effectOptions: { data: string; label: string }[];
  showDuration?: boolean;
  disabled?: boolean;
  onChange: (next: EffectValue) => void;
}) {
  // HyperHDR distinguishes solid colors (`type: "color"`) from named animations
  // (`type: "effect"`). The UI merges both into one dropdown using `"__solid__"`
  // as the sentinel option for solid-color mode.
  const selectedDropdownValue =
    value.type === "color" ? "__solid__" : value.effect;

  // Preserve an unknown/custom effect name if HyperHDR returned one that is not
  // in the fetched `effectOptions` list so the dropdown still displays it.
  const optionsWithCurrent = effectOptions.some(
    (o) => o.data === selectedDropdownValue
  )
    ? effectOptions
    : [
        ...effectOptions,
        { data: selectedDropdownValue, label: selectedDropdownValue },
      ];

  return (
    <div
      style={{
        opacity: disabled ? 0.55 : 1,
        pointerEvents: disabled ? "none" : "auto",
      }}
    >
      <PanelSection title={title}>
        <PanelSectionRow>
          <div className="hyperled-transparent-field" style={{ width: "100%" }}>
            <ToggleField
              disabled={disabled}
              label={enableLabel}
              description={enableDescription}
              checked={Boolean(value.enable)}
              onChange={(v) => onChange({ ...value, enable: v })}
            />
          </div>
        </PanelSectionRow>

        {value.enable && (
          <>
            <PanelSectionRow>
              <div className="hyperled-transparent-field" style={{ width: "100%" }}>
                <Field label={effectLabel} description={effectDescription}>
                  <HyperledDropdown
                    label={effectLabel}
                    disabled={disabled}
                    rgOptions={optionsWithCurrent}
                    selectedOption={selectedDropdownValue}
                    onChange={(opt) => {
                      const val = String(opt.data);
                      if (val === "__solid__") {
                        onChange({
                          ...value,
                          type: "color",
                        });
                      } else {
                        onChange({
                          ...value,
                          type: "effect",
                          effect: val,
                        });
                      }
                    }}
                  />
                </Field>
              </div>
            </PanelSectionRow>

            {value.type === "color" && (
              <>
                <InlineSliderRow
                  disabled={disabled}
                  label="Solid Color — Red"
                  description="Red component (0–255) for the solid color"
                  value={value.color[0]}
                  min={0}
                  max={255}
                  step={1}
                  onChange={(v) =>
                    onChange({
                      ...value,
                      color: [v, value.color[1], value.color[2]],
                    })
                  }
                />

                <InlineSliderRow
                  disabled={disabled}
                  label="Solid Color — Green"
                  description="Green component (0–255) for the solid color"
                  value={value.color[1]}
                  min={0}
                  max={255}
                  step={1}
                  onChange={(v) =>
                    onChange({
                      ...value,
                      color: [value.color[0], v, value.color[2]],
                    })
                  }
                />

                <InlineSliderRow
                  disabled={disabled}
                  label="Solid Color — Blue"
                  description="Blue component (0–255) for the solid color"
                  value={value.color[2]}
                  min={0}
                  max={255}
                  step={1}
                  onChange={(v) =>
                    onChange({
                      ...value,
                      color: [value.color[0], value.color[1], v],
                    })
                  }
                />
              </>
            )}

            {showDuration && (
              <InlineSliderRow
                disabled={disabled}
                label="Duration (ms)"
                description="How long the startup effect runs"
                value={value.duration_ms ?? 3000}
                min={500}
                max={15000}
                step={500}
                onChange={(v) =>
                  onChange({
                    ...value,
                    duration_ms: v,
                  })
                }
              />
            )}
          </>
        )}
      </PanelSection>
    </div>
  );
}

