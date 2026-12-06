/**
 * Profile-copying UI for loading settings from an existing saved profile
 * (Global `"default"` or another game) and applying them to the active profile.
 *
 * Exports both the trigger row (`LoadSavedProfileRow`) used inside the Global
 * and Custom Game tabs and the standalone `ModalRoot` picker dialog
 * (`LoadGameProfileModal`) opened via Decky's `showModal`.
 */
import { useEffect, useMemo, useState } from "react";
import { DialogButton, Field, Focusable, ModalRoot, PanelSectionRow, TextField } from "@decky/ui";
import { FaCopy } from "react-icons/fa";
import { listGameProfiles } from "../../api";
import { GameProfileSummary } from "../../types";
import { getErrorMessage } from "../../utils/normalize";

/** Number of profile rows rendered per page to keep gamepad scrolling responsive. */
const PROFILE_LIST_PAGE_SIZE = 50;

/**
 * Settings row displaying the "Load & Apply Saved Profile" button that opens
 * `LoadGameProfileModal`.
 */
export function LoadSavedProfileRow({
  description,
  disabled,
  onClick,
}: {
  description: string;
  disabled: boolean;
  onClick: () => void;
}) {
  const [focused, setFocused] = useState(false);

  return (
    <PanelSectionRow>
      <div className="hyperled-transparent-field" style={{ width: "100%" }}>
        <Field label="Saved Profiles" description={description}>
          <div
            style={{ display: "flex" }}
            onFocusCapture={() => setFocused(true)}
            onBlurCapture={() => setFocused(false)}
          >
            <DialogButton
              className={`hyperled-action-btn${
                focused && !disabled ? " hyperled-focused" : ""
              }`}
              disabled={disabled}
              onClick={onClick}
              style={{
                width: "auto",
                height: "38px",
                margin: 0,
                padding: "0 14px",
                fontSize: "13px",
                fontWeight: focused && !disabled ? 700 : 600,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: "8px",
                whiteSpace: "nowrap",
              }}
            >
              <FaCopy />
              <span>Load &amp; Apply Saved Profile</span>
            </DialogButton>
          </div>
        </Field>
      </div>
    </PanelSectionRow>
  );
}

/**
 * Searchable, paginated modal listing all saved HyperLED profiles except the
 * current target (`targetAppId`). Selecting an entry closes the modal first
 * and invokes `onSelectSource` so the parent tab can copy and apply its config.
 */
export function LoadGameProfileModal({
  targetAppId,
  targetGameLabel,
  onSelectSource,
  closeModal,
}: {
  targetAppId: string;
  targetGameLabel: string;
  onSelectSource: (source: GameProfileSummary) => void;
  closeModal?: () => void;
}) {
  const [profiles, setProfiles] = useState<GameProfileSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [visibleCount, setVisibleCount] = useState(PROFILE_LIST_PAGE_SIZE);

  // Fetch all saved profiles from the backend and exclude the target profile so
  // users cannot redundantly copy a profile onto itself.
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    void listGameProfiles()
      .then((items) => {
        if (cancelled) return;
        const filtered = (Array.isArray(items) ? items : []).filter(
          (p) => p.app_id !== targetAppId
        );
        setProfiles(filtered);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(getErrorMessage(err));
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [targetAppId]);

  const filteredProfiles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return profiles;
    return profiles.filter(
      (p) =>
        (p.name || "").toLowerCase().includes(q) ||
        p.app_id.toLowerCase().includes(q)
    );
  }, [profiles, searchQuery]);

  const visibleProfiles = useMemo(
    () => filteredProfiles.slice(0, visibleCount),
    [filteredProfiles, visibleCount]
  );
  const remainingCount = filteredProfiles.length - visibleProfiles.length;

  return (
    <ModalRoot onCancel={closeModal} closeModal={closeModal}>
      <style>{`
        .ModalOverlayBackground {
          background: rgba(0, 0, 0, 0.55) !important;
        }
      `}</style>
      <Focusable
        flow-children="column"
        style={{
          width: "min(520px, 85vw)",
          maxHeight: "70vh",
          display: "flex",
          flexDirection: "column",
          backgroundColor: "#0e141b",
          borderRadius: "10px",
          border: "1px solid rgba(255, 255, 255, 0.16)",
          boxShadow: "0 12px 36px rgba(0, 0, 0, 0.75)",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            padding: "14px 16px",
            borderBottom: "1px solid rgba(255, 255, 255, 0.1)",
            display: "flex",
            flexDirection: "column",
            gap: "10px",
          }}
        >
          <div
            style={{
              fontSize: "15px",
              fontWeight: 700,
              color: "#ffffff",
            }}
          >
            Load &amp; Apply Profile to {targetGameLabel}
          </div>
          {!loading && !error && profiles.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              <TextField
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  setVisibleCount(PROFILE_LIST_PAGE_SIZE);
                }}
                placeholder="Search by game name or App ID..."
              />
              <div style={{ fontSize: "11px", opacity: 0.65 }}>
                {searchQuery.trim()
                  ? `${filteredProfiles.length} of ${profiles.length} profiles match`
                  : `Showing ${visibleProfiles.length} of ${profiles.length} profiles`}
              </div>
            </div>
          )}
        </div>

        <div
          style={{
            flex: 1,
            overflowY: "auto",
            padding: "12px 16px",
            display: "flex",
            flexDirection: "column",
            gap: "8px",
          }}
        >
          {loading && (
            <div style={{ fontSize: "12px", opacity: 0.75 }}>
              Loading saved profiles...
            </div>
          )}

          {error && (
            <div style={{ fontSize: "12px", color: "#ff8a80" }}>
              Failed to load profiles: {error}
            </div>
          )}

          {!loading && !error && profiles.length === 0 && (
            <div style={{ fontSize: "12px", opacity: 0.75, lineHeight: 1.45 }}>
              No other saved profiles found.
            </div>
          )}

          {!loading && !error && profiles.length > 0 && filteredProfiles.length === 0 && (
            <div style={{ fontSize: "12px", opacity: 0.75, lineHeight: 1.45 }}>
              No profiles match &ldquo;{searchQuery.trim()}&rdquo;.
            </div>
          )}

          {!loading &&
            !error &&
            visibleProfiles.map((item) => (
              <DialogButton
                key={item.app_id}
                onClick={() => {
                  // Close the picker before triggering the async copy/apply so
                  // status banners are immediately visible on the parent modal.
                  closeModal?.();
                  onSelectSource(item);
                }}
                style={{
                  width: "100%",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "10px",
                  padding: "10px 12px",
                  fontSize: "13px",
                  textAlign: "left",
                }}
              >
                <span
                  style={{
                    fontWeight: 600,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {item.name || `App ${item.app_id}`}
                </span>
                <span
                  style={{
                    fontSize: "11px",
                    opacity: 0.65,
                    flexShrink: 0,
                  }}
                >
                  {item.app_id === "default"
                    ? "Global profile"
                    : `ID ${item.app_id}`}
                </span>
              </DialogButton>
            ))}

          {!loading && !error && remainingCount > 0 && (
            <DialogButton
              onClick={() =>
                setVisibleCount((prev) => prev + PROFILE_LIST_PAGE_SIZE)
              }
              style={{
                width: "100%",
                padding: "10px 12px",
                fontSize: "12px",
                fontWeight: 600,
                textAlign: "center",
                opacity: 0.9,
              }}
            >
              Show {Math.min(PROFILE_LIST_PAGE_SIZE, remainingCount)} more (
              {remainingCount} remaining)
            </DialogButton>
          )}
        </div>
      </Focusable>
    </ModalRoot>
  );
}

