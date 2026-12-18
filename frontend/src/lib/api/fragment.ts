/**
 * Tokens from email links arrive in the URL fragment (#token=...). Browsers
 * never send the fragment to any server, so it stays out of access logs,
 * proxies and Referer headers. A page reads it once, removes it from the
 * address bar and history, and sends it only in a POST body.
 */
export function tokenFromFragment(hash: string): string | null {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!raw) return null;
  const token = new URLSearchParams(raw).get("token");
  return token && token.length <= 200 ? token : null;
}

/** Reads the token and replaces the URL with one without the fragment. */
export function takeFragmentToken(win: Window = window): string | null {
  const token = tokenFromFragment(win.location.hash);
  if (win.location.hash) {
    win.history.replaceState(win.history.state, "", win.location.pathname + win.location.search);
  }
  return token;
}
