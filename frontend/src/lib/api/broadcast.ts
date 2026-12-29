/**
 * Telling this browser's other tabs of this app about logins and logouts.
 *
 * Each tab keeps its own access token in memory, but they share one refresh
 * cookie. When one tab logs out (revoking that cookie) or switches business
 * (replacing it), the others must drop their token and cached data at once,
 * not when their token happens to expire.
 */
export type AuthMessage = { type: "logout" } | { type: "session-changed"; tenantId: string };

export interface AuthChannel {
  post(message: AuthMessage): void;
  subscribe(listener: (message: AuthMessage) => void): () => void;
  close(): void;
}

/** Not the product's name: a rename would cut open tabs off from new ones. */
export const AUTH_CHANNEL = "auth";

function isAuthMessage(value: unknown): value is AuthMessage {
  if (typeof value !== "object" || value === null) return false;
  const message = value as Record<string, unknown>;
  return message.type === "logout" || (message.type === "session-changed" && typeof message.tenantId === "string");
}

export function createAuthChannel(name: string = AUTH_CHANNEL): AuthChannel {
  if (typeof BroadcastChannel === "undefined") {
    return { post() {}, subscribe: () => () => {}, close() {} };
  }
  const channel = new BroadcastChannel(name);
  const listeners = new Set<(message: AuthMessage) => void>();
  channel.onmessage = (event: MessageEvent) => {
    if (!isAuthMessage(event.data)) return; // anything else on the channel is ignored
    for (const listener of listeners) listener(event.data);
  };
  return {
    post: (message) => channel.postMessage(message),
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    close: () => channel.close(),
  };
}
