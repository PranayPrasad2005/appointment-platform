/**
 * The manage link's token: /book/<slug>/manage#t=<token>.
 *
 * Unlike email tokens (#token=, read once and removed), this one stays in the
 * address bar: the link is the customer's way back to the booking until it is
 * cancelled or starts, so a reload or a bookmark must keep working. It is
 * still never sent to a server in a URL: the fragment stays in the browser,
 * and the page posts the token in a request body. The page also sends
 * Referrer-Policy: no-referrer (next.config.ts).
 */
const MIN = 20; // the API's ManageToken length limits
const MAX = 200;

export function manageTokenFrom(hash: string): string | null {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!raw) return null;
  const token = new URLSearchParams(raw).get("t");
  return token && token.length >= MIN && token.length <= MAX ? token : null;
}
