/**
 * The public page's booking attempt, kept in sessionStorage so a reload or a
 * retry reuses its Idempotency-Key (the API then returns the booking the first
 * attempt made instead of booking twice).
 *
 * It holds the request body, which has the customer's name, phone, email and
 * note. So it is short-lived: saved only when Confirm is pressed, removed on
 * success or "Start over", and ignored (and removed) 30 minutes after it was
 * saved. sessionStorage belongs to one tab and dies with it; no other site can
 * read it. The access token rule (memory only) is about login sessions; this
 * page has none.
 */
import type { KeyStore, PendingAttempt } from "../booking/submit";

export const ATTEMPT_TTL_MS = 30 * 60_000;

interface Stored extends PendingAttempt {
  savedAt: number;
}

export interface AttemptStoreOptions {
  storage?: Storage | undefined;
  now?: () => number;
}

function browserStorage(): Storage | undefined {
  try {
    return typeof window === "undefined" ? undefined : window.sessionStorage;
  } catch {
    return undefined; // storage disabled (some private modes): fall back to memory
  }
}

/** Not the product's name: a rename would lose the attempts that are under way. */
export function attemptKey(slug: string): string {
  return `booking-attempt.${slug}`;
}

function isStored(value: unknown): value is Stored {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return typeof v.key === "string" && typeof v.body === "string" && typeof v.savedAt === "number";
}

export function attemptStore(slug: string, options: AttemptStoreOptions = {}): KeyStore {
  const storage = "storage" in options ? options.storage : browserStorage();
  const now = options.now ?? Date.now;
  const name = attemptKey(slug);
  let memory: Stored | null = null;

  function read(): Stored | null {
    let value: Stored | null = memory;
    if (storage) {
      try {
        const raw = storage.getItem(name);
        const parsed: unknown = raw ? JSON.parse(raw) : null;
        value = isStored(parsed) ? parsed : null;
      } catch {
        value = null;
      }
    }
    if (value && now() - value.savedAt > ATTEMPT_TTL_MS) {
      clear();
      return null;
    }
    return value;
  }

  function clear(): void {
    memory = null;
    try {
      storage?.removeItem(name);
    } catch {
      // nothing to do
    }
  }

  return {
    load: () => {
      const value = read();
      return value ? { key: value.key, body: value.body } : null;
    },
    save: (attempt) => {
      const value: Stored = { ...attempt, savedAt: now() };
      memory = value;
      try {
        storage?.setItem(name, JSON.stringify(value));
      } catch {
        // quota or disabled storage: the in-memory copy still covers retries in this page
      }
    },
    clear,
  };
}
