/**
 * Shared status/error banner store and UI components (`TitleView`, `StatusBannerBadge`).
 *
 * Uses a lightweight module-level pub/sub store instead of React Context because
 * Decky mounts `titleView`, `content`, and `showModal(...)` in separate React
 * roots that cannot share a common Context provider.
 */
import { useEffect, useState } from "react";
import { staticClasses } from "@decky/ui";
import { FaCheckCircle, FaExclamationCircle, FaInfoCircle } from "react-icons/fa";
import { ScrollingLabel } from "./common/ScrollingLabel";
import { StatusBanner, StatusBannerTone } from "../types";

const MAX_AUTO_SCROLL_DURATION_MS = 18000;

// Module-level store shared across Decky's separate React roots.
let currentStatus: StatusBanner | null = null;
let statusTimer: ReturnType<typeof setTimeout> | null = null;
let statusShownAt = 0;
let statusExpiresAt = 0;
let statusSeq = 0;
const statusListeners = new Set<(s: StatusBanner | null) => void>();

export function resolveStatusBannerTone(status: StatusBanner): StatusBannerTone {
  if (status.isError || status.tone === "error") return "error";
  if (status.tone === "info") return "info";
  return "success";
}

export function getStatusBannerPalette(tone: StatusBannerTone): {
  backgroundColor: string;
  border: string;
  color: string;
} {
  if (tone === "error") {
    return {
      backgroundColor: "rgba(244, 67, 54, 0.2)",
      border: "1px solid rgba(244, 67, 54, 0.5)",
      color: "#ff8a80",
    };
  }
  if (tone === "info") {
    return {
      backgroundColor: "rgba(26, 159, 255, 0.2)",
      border: "1px solid rgba(26, 159, 255, 0.5)",
      color: "#bfe3ff",
    };
  }
  return {
    backgroundColor: "rgba(76, 175, 80, 0.2)",
    border: "1px solid rgba(76, 175, 80, 0.5)",
    color: "#a5d6a7",
  };
}

function scheduleDismissTimer(delayMs: number) {
  if (statusTimer) {
    clearTimeout(statusTimer);
    statusTimer = null;
  }
  statusExpiresAt = Date.now() + delayMs;
  statusTimer = setTimeout(() => {
    currentStatus = null;
    statusTimer = null;
    statusShownAt = 0;
    statusExpiresAt = 0;
    statusListeners.forEach((listener) => listener(null));
  }, delayMs);
}

/**
 * Updates the global status banner and broadcasts to all mounted subscribers.
 * Every banner auto-dismisses after its timeout (`durationMs`, defaulting to
 * 2.5s for concise confirmations, 4.5s for longer messages, and 5s for errors)
 * so transient notifications never permanently hide the modal's telemetry bar.
 */
export function setStatusBanner(
  next:
    | StatusBanner
    | null
    | ((prev: StatusBanner | null) => StatusBanner | null)
) {
  const raw = typeof next === "function" ? next(currentStatus) : next;
  const resolved = raw ? { ...raw, id: ++statusSeq } : null;
  currentStatus = resolved;
  if (statusTimer) {
    clearTimeout(statusTimer);
    statusTimer = null;
  }
  if (resolved) {
    const defaultDurationMs = resolved.isError
      ? 5000
      : resolved.text.length > 60
        ? 4500
        : 2500;
    const timeoutMs =
      typeof resolved.durationMs === "number" && resolved.durationMs > 0
        ? resolved.durationMs
        : defaultDurationMs;
    statusShownAt = Date.now();
    scheduleDismissTimer(timeoutMs);
  } else {
    statusShownAt = 0;
    statusExpiresAt = 0;
  }
  statusListeners.forEach((listener) => listener(resolved));
}

/**
 * Extends the active status banner's lifetime when a mounted notification label
 * overflows its container and needs additional time to scroll to the end.
 */
export function ensureStatusBannerMinDuration(minDurationMs: number) {
  if (!currentStatus || statusShownAt <= 0) return;
  const clampedMs = Math.min(MAX_AUTO_SCROLL_DURATION_MS, Math.ceil(minDurationMs));
  const targetExpiresAt = statusShownAt + clampedMs;
  if (targetExpiresAt <= statusExpiresAt + 50) return;
  const remainingMs = Math.max(100, targetExpiresAt - Date.now());
  scheduleDismissTimer(remainingMs);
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

/**
 * Compact pill badge used in overlay and QAM headers to display success, info,
 * and error banners, automatically scrolling text that exceeds available space.
 */
export function StatusBannerBadge({
  status,
  compact = false,
}: {
  status: StatusBanner;
  compact?: boolean;
}) {
  const tone = resolveStatusBannerTone(status);
  const palette = getStatusBannerPalette(tone);
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: "5px",
        padding: compact ? "2px 8px" : "3px 8px",
        borderRadius: "4px",
        fontSize: "11px",
        fontWeight: 500,
        lineHeight: 1.3,
        flex: "0 1 auto",
        minWidth: 0,
        maxWidth: "100%",
        overflow: "hidden",
        backgroundColor: palette.backgroundColor,
        border: palette.border,
        color: palette.color,
      }}
    >
      {tone === "error" ? (
        <FaExclamationCircle style={{ flexShrink: 0 }} />
      ) : tone === "info" ? (
        <FaInfoCircle style={{ flexShrink: 0 }} />
      ) : (
        <FaCheckCircle style={{ flexShrink: 0 }} />
      )}
      <ScrollingLabel
        text={status.text}
        fillContainer={false}
        variant="notification"
        resetKey={status.id}
        onOverflowDurationMs={ensureStatusBannerMinDuration}
        textStyle={{
          fontSize: "11px",
          fontWeight: 500,
          lineHeight: 1.3,
          color: palette.color,
        }}
      />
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
  statusShownAt = 0;
  statusExpiresAt = 0;
  statusListeners.clear();
}

/**
 * Custom Decky QAM header. Displays transient non-error badges (`!status.isError`);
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
      {status && !status.isError && <StatusBannerBadge status={status} compact />}
    </div>
  );
}

