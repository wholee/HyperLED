/**
 * Shared status/error banner store and UI components (`TitleView`, `StatusBannerBadge`).
 *
 * Uses a lightweight module-level pub/sub store instead of React Context because
 * Decky mounts `titleView`, `content`, and `showModal(...)` in separate React
 * roots that cannot share a common Context provider.
 */
import { useEffect, useState } from "react";
import { staticClasses } from "@decky/ui";
import { FaCheckCircle, FaExclamationCircle } from "react-icons/fa";
import { StatusBanner } from "../types";

// Module-level store shared across Decky's separate React roots.
let currentStatus: StatusBanner | null = null;
let statusTimer: ReturnType<typeof setTimeout> | null = null;
const statusListeners = new Set<(s: StatusBanner | null) => void>();

/**
 * Updates the global status banner and broadcasts to all mounted subscribers.
 * Non-error banners auto-dismiss after 2.5s; error banners stay visible until
 * explicitly cleared or replaced.
 */
export function setStatusBanner(
  next:
    | StatusBanner
    | null
    | ((prev: StatusBanner | null) => StatusBanner | null)
) {
  const resolved = typeof next === "function" ? next(currentStatus) : next;
  currentStatus = resolved;
  if (statusTimer) {
    clearTimeout(statusTimer);
    statusTimer = null;
  }
  if (resolved && !resolved.isError) {
    statusTimer = setTimeout(() => {
      currentStatus = null;
      statusTimer = null;
      statusListeners.forEach((listener) => listener(null));
    }, 2500);
  }
  statusListeners.forEach((listener) => listener(resolved));
}

/** Subscribes a React component to the shared `StatusBanner` store. */
export function useStatusBanner(): StatusBanner | null {
  const [status, setStatus] = useState<StatusBanner | null>(currentStatus);
  useEffect(() => {
    statusListeners.add(setStatus);
    // Sync immediately in case `currentStatus` changed between initial render and effect mount.
    setStatus(currentStatus);
    return () => {
      statusListeners.delete(setStatus);
    };
  }, []);
  return status;
}

/** Compact pill badge used in modal headers to display both success and error banners. */
export function StatusBannerBadge({ status }: { status: StatusBanner }) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: "5px",
        padding: "3px 8px",
        borderRadius: "4px",
        fontSize: "11px",
        fontWeight: 500,
        lineHeight: 1.3,
        flexShrink: 0,
        backgroundColor: status.isError
          ? "rgba(244, 67, 54, 0.2)"
          : "rgba(76, 175, 80, 0.2)",
        border: status.isError
          ? "1px solid rgba(244, 67, 54, 0.5)"
          : "1px solid rgba(76, 175, 80, 0.5)",
        color: status.isError ? "#ff8a80" : "#a5d6a7",
      }}
    >
      {status.isError ? (
        <FaExclamationCircle style={{ flexShrink: 0 }} />
      ) : (
        <FaCheckCircle style={{ flexShrink: 0 }} />
      )}
      <span>{status.text}</span>
    </div>
  );
}

/** Cancels any pending auto-dismiss timer and clears all listeners on plugin dismount. */
export function clearStatusBanner() {
  if (statusTimer) {
    clearTimeout(statusTimer);
    statusTimer = null;
  }
  currentStatus = null;
  statusListeners.clear();
}

/**
 * Custom Decky QAM header. Displays only transient success badges (`!status.isError`);
 * error banners are rendered full-width inside `Content` so long messages are not clipped.
 */
export function TitleView() {
  const status = useStatusBanner();

  return (
    <div
      className={staticClasses.Title}
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        width: "100%",
        gap: "8px",
        minWidth: 0,
      }}
    >
      <span style={{ flexShrink: 0 }}>HyperLED</span>
      {status && !status.isError && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "5px",
            padding: "2px 8px",
            borderRadius: "4px",
            fontSize: "11px",
            fontWeight: 500,
            lineHeight: 1.3,
            flexShrink: 0,
            backgroundColor: "rgba(76, 175, 80, 0.2)",
            border: "1px solid rgba(76, 175, 80, 0.5)",
            color: "#a5d6a7",
          }}
        >
          <FaCheckCircle style={{ flexShrink: 0 }} />
          <span>{status.text}</span>
        </div>
      )}
    </div>
  );
}

