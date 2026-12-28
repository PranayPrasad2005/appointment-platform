/**
 * A random version 4 UUID, in every browser context.
 *
 * Browsers offer crypto.randomUUID only on https and localhost, so it is missing
 * when a phone opens the app at http://192.168.x.x. crypto.getRandomValues is there
 * everywhere and just as unpredictable. Never Math.random: its values can be guessed,
 * and these serve as idempotency keys and the CSP nonce.
 */
export function randomUuid(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6]! & 0x0f) | 0x40; // version 4
  bytes[8] = (bytes[8]! & 0x3f) | 0x80; // the RFC 9562 variant
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}
