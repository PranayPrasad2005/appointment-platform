import { webcrypto } from "node:crypto";

import { describe, expect, it, vi } from "vitest";

import { BookingSubmitter } from "./booking/submit";
import { randomUuid } from "./random-uuid";

const V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/** What a browser offers on http://192.168.x.x: getRandomValues, but no randomUUID. */
function insecureContext(fill?: number) {
  const getRandomValues = vi.fn((bytes: Uint8Array<ArrayBuffer>) =>
    fill === undefined ? webcrypto.getRandomValues(bytes) : bytes.fill(fill),
  );
  vi.stubGlobal("crypto", { getRandomValues });
  return getRandomValues;
}

describe("randomUuid", () => {
  it("uses crypto.randomUUID where it exists", () => {
    const randomUUID = vi.fn(() => "9b2f3c1e-6a53-4d0e-8f43-0c9a4f1f2b77");
    vi.stubGlobal("crypto", { randomUUID });
    expect(randomUuid()).toBe("9b2f3c1e-6a53-4d0e-8f43-0c9a4f1f2b77");
  });

  it("builds the exact v4 layout from the random bytes, leading zeros included", () => {
    insecureContext(0x00);
    expect(randomUuid()).toBe("00000000-0000-4000-8000-000000000000");
    insecureContext(0xff);
    expect(randomUuid()).toBe("ffffffff-ffff-4fff-bfff-ffffffffffff");
  });

  it("gives different v4 UUIDs without randomUUID, and never asks Math.random", () => {
    const getRandomValues = insecureContext();
    const mathRandom = vi.spyOn(Math, "random");
    const made = Array.from({ length: 1000 }, randomUuid);
    expect(made.filter((uuid) => !V4.test(uuid))).toEqual([]);
    expect(new Set(made).size).toBe(1000);
    expect(getRandomValues).toHaveBeenCalledTimes(1000);
    expect(mathRandom).not.toHaveBeenCalled();
  });

  it("gives a booking its idempotency key without randomUUID", () => {
    insecureContext();
    expect(new BookingSubmitter().keyFor({ service_id: "s" })).toMatch(V4);
  });
});
