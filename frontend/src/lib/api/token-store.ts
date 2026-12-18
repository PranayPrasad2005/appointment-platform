/**
 * The access token, in memory only.
 *
 * Never in localStorage, sessionStorage or a readable cookie: script injected
 * into the page (XSS) could read those and keep using the token elsewhere.
 * In memory, it lives only as long as this tab, and a reload gets a new one
 * from the HttpOnly refresh cookie (see refresh.ts).
 *
 * The tenant id travels with the token, so the session can notice when a
 * refresh hands back a session for another business (another tab switched).
 */
export interface TokenState {
  token: string;
  tenantId: string;
}

export type TokenListener = (next: TokenState | null, previous: TokenState | null) => void;

export interface TokenStore {
  get(): TokenState | null;
  set(next: TokenState | null): void;
  subscribe(listener: TokenListener): () => void;
}

export function createTokenStore(): TokenStore {
  let current: TokenState | null = null;
  const listeners = new Set<TokenListener>();
  return {
    get: () => current,
    set(next) {
      const previous = current;
      current = next;
      if (previous?.token === next?.token && previous?.tenantId === next?.tenantId) return;
      for (const listener of listeners) listener(next, previous);
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/** The app's one store. Tests create their own with createTokenStore(). */
export const tokenStore = createTokenStore();
