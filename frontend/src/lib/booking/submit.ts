/**
 * Sending a new booking safely over a flaky connection.
 *
 * One submission has one Idempotency-Key. If the request fails in a way that
 * leaves us unsure whether the booking was made (the network dropped, or the
 * server answered 503 try_again), the retry carries the same key, and the API
 * returns the booking the first attempt made instead of booking twice
 * (Phase 3a: the key and the booking commit together).
 *
 * - The key changes only when the body changes (another slot, another
 *   customer) or after a success; a retry of the same body keeps it.
 * - 503 try_again: the database gave up after three deadlocks. Wait for
 *   Retry-After (1 second if absent) and send again, up to three times.
 * - 409 slot_taken / slot_unavailable: someone else got the time. Not retried;
 *   the form refreshes the slots and keeps everything else.
 *
 * Where the key is kept is a `KeyStore`: memory by default (the dashboard),
 * sessionStorage on the public booking page, so a reload reuses it too
 * (src/lib/public/attempt-store.ts).
 */
import { ApiError } from "../api/errors";
import { randomUuid } from "../random-uuid";

export const MAX_BUSY_RETRIES = 3;

export function isSlotConflict(error: unknown): boolean {
  return error instanceof ApiError && (error.code === "slot_taken" || error.code === "slot_unavailable");
}

export function isBusy(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 503 && error.code === "try_again";
}

export interface SubmitOptions {
  /** Waits between busy retries; tests pass a fake. */
  sleep?: (ms: number) => Promise<void>;
  /** Told before each busy retry, e.g. to show "Busy, trying again…". */
  onRetry?: (attempt: number, waitSeconds: number) => void;
}

const realSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function defaultKey(): string {
  return randomUuid(); // 36 characters: within the API's 16-128
}

/** One attempt that may or may not have reached the server: its key and the exact body sent. */
export interface PendingAttempt {
  key: string;
  body: string; // JSON.stringify of the body
}

export interface KeyStore {
  load(): PendingAttempt | null;
  save(attempt: PendingAttempt): void;
  clear(): void;
}

export function memoryKeyStore(): KeyStore {
  let attempt: PendingAttempt | null = null;
  return {
    load: () => attempt,
    save: (next) => {
      attempt = next;
    },
    clear: () => {
      attempt = null;
    },
  };
}

export class BookingSubmitter<Body> {
  private readonly newKey: () => string;
  private readonly store: KeyStore;

  constructor(newKey: () => string = defaultKey, store: KeyStore = memoryKeyStore()) {
    this.newKey = newKey;
    this.store = store;
  }

  /** The key for this body: the previous one if the body is unchanged and not yet booked. */
  keyFor(body: Body): string {
    const text = JSON.stringify(body);
    const pending = this.store.load();
    if (pending && pending.body === text) return pending.key;
    const key = this.newKey();
    this.store.save({ key, body: text });
    return key;
  }

  /** Forget the key, so the next submission is a new booking. */
  reset(): void {
    this.store.clear();
  }

  async submit<T>(body: Body, send: (body: Body, key: string) => Promise<T>, options: SubmitOptions = {}): Promise<T> {
    const sleep = options.sleep ?? realSleep;
    const key = this.keyFor(body);
    for (let attempt = 0; ; attempt += 1) {
      try {
        const result = await send(body, key);
        this.reset();
        return result;
      } catch (error) {
        if (isBusy(error) && attempt < MAX_BUSY_RETRIES) {
          const wait = error.retryAfterSeconds ?? 1;
          options.onRetry?.(attempt + 1, wait);
          await sleep(wait * 1000);
          continue;
        }
        // Anything else: keep the key, so pressing "Book" again for the same body cannot book twice.
        throw error;
      }
    }
  }
}
