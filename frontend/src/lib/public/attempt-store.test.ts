import { describe, expect, it } from "vitest";

import { BookingSubmitter } from "../booking/submit";

import { ATTEMPT_TTL_MS, attemptKey, attemptStore } from "./attempt-store";

const body = { service_id: "s", start_at: "2026-12-22T04:30:00Z", customer: { name: "Priya", phone: "98765 43210" } };

function keys() {
  let n = 0;
  return () => `key-${String((n += 1)).padStart(16, "0")}`;
}

describe("attemptStore", () => {
  it("keeps the key in sessionStorage, so a new page (a reload) reuses it", async () => {
    sessionStorage.clear();
    const first = new BookingSubmitter<typeof body>(keys(), attemptStore("asha"));
    await expect(first.submit(body, async () => Promise.reject(new Error("network")))).rejects.toThrow();
    expect(JSON.parse(sessionStorage.getItem(attemptKey("asha"))!)).toMatchObject({ key: "key-0000000000000001" });

    // "Reload": a fresh submitter and store, same tab storage.
    const sent: string[] = [];
    const second = new BookingSubmitter<typeof body>(() => "key-should-not-be-used", attemptStore("asha"));
    await second.submit(body, async (_b, key) => void sent.push(key));
    expect(sent).toEqual(["key-0000000000000001"]);
    expect(sessionStorage.getItem(attemptKey("asha"))).toBeNull(); // cleared on success
  });

  it("makes a new key when the body changes", () => {
    sessionStorage.clear();
    const submitter = new BookingSubmitter<typeof body>(keys(), attemptStore("asha"));
    expect(submitter.keyFor(body)).toBe("key-0000000000000001");
    expect(submitter.keyFor({ ...body, start_at: "2026-12-22T05:00:00Z" })).toBe("key-0000000000000002");
  });

  it("forgets an attempt older than 30 minutes", () => {
    sessionStorage.clear();
    let now = 1_000_000;
    const store = attemptStore("asha", { storage: sessionStorage, now: () => now });
    store.save({ key: "k".repeat(16), body: "{}" });
    now += ATTEMPT_TTL_MS;
    expect(store.load()).not.toBeNull();
    now += 1;
    expect(store.load()).toBeNull();
    expect(sessionStorage.getItem(attemptKey("asha"))).toBeNull(); // personal details removed, not just ignored
  });

  it("keeps each business's attempt apart", () => {
    sessionStorage.clear();
    attemptStore("asha").save({ key: "a".repeat(16), body: "{}" });
    expect(attemptStore("bloom").load()).toBeNull();
  });

  it("works in memory when storage is unavailable", () => {
    const store = attemptStore("asha", { storage: undefined });
    store.save({ key: "m".repeat(16), body: "{}" });
    expect(store.load()?.key).toBe("m".repeat(16));
    store.clear();
    expect(store.load()).toBeNull();
  });

  it("ignores a corrupted entry", () => {
    sessionStorage.setItem(attemptKey("asha"), "{not json");
    expect(attemptStore("asha").load()).toBeNull();
  });
});
