/**
 * Platform-agnostic RPC & event transport adapter for `@hyperled/ui`.
 *
 * Bridges shared editors to either Decky Loader (`callable` / `addEventListener` /
 * `toaster`) in SteamOS Gaming Mode or HTTP `POST /api/<method>` + Server-Sent
 * Events (`EventSource("/api/events")`) in the Desktop/Phone Web UI.
 */
import { ReactNode, createContext, useContext } from "react";

export type TransportNotificationTone = "success" | "info" | "error";

export interface TransportNotificationOptions {
  isError?: boolean;
  tone?: TransportNotificationTone;
  durationMs?: number;
}

export interface HyperledTransport {
  call: <TResult = unknown>(method: string, ...args: unknown[]) => Promise<TResult>;
  subscribe?: (event: string, handler: (payload: unknown) => void) => () => void;
  toast?: (title: string, body: string, isError?: boolean) => void;
  notify?: (text: string, options?: TransportNotificationOptions) => void;
  clearNotification?: () => void;
}

const TransportContext = createContext<HyperledTransport | null>(null);

export function HyperledTransportProvider({
  transport,
  children,
}: {
  transport: HyperledTransport;
  children: ReactNode;
}) {
  return (
    <TransportContext.Provider value={transport}>
      {children}
    </TransportContext.Provider>
  );
}

export function useHyperledTransport(): HyperledTransport {
  const ctx = useContext(TransportContext);
  if (!ctx) {
    throw new Error("useHyperledTransport must be used inside HyperledTransportProvider");
  }
  return ctx;
}
