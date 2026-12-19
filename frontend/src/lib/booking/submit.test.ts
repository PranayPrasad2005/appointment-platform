import { describe, expect, it, vi } from "vitest";

import { ApiError, networkError } from "../api/errors";

import { BookingSubmitter, isSlotConflict } from "./submit";

function keys() {
  let n = 0;
  return () => `key-${String((n += 1)).padStart(16, "0")}`;
}

const busy = (seconds?: number) =>
  new ApiError({ status: 503, code: "try_again", message: "Please try again.", retryAfterSeconds: seconds });
const taken = new ApiError({ status: 409, code: "slot_taken", message: "That time was just booked by someone else." });
const body = { service_id: "s", start_at: "2026-12-21T04:30:00Z" };

describe("BookingSubmitter", () => {
  it("retries a 503 try_again after Retry-After with the same key", async () => {
    const submitter = new BookingSubmitter<typeof body>(keys());
    const send = vi.fn().mockRejectedValueOnce(busy(2)).mockRejectedValueOnce(busy()).mockResolvedValueOnce({ id: "b1" });
    const sleep = vi.fn(async () => {});
    const onRetry = vi.fn();
    await expect(submitter.submit(body, send, { sleep, onRetry })).resolves.toEqual({ id: "b1" });
    expect(send.mock.calls.map((call) => call[1])).toEqual(Array(3).fill("key-0000000000000001"));
    expect(sleep.mock.calls).toEqual([[2000], [1000]]);
    expect(onRetry.mock.calls).toEqual([[1, 2], [2, 1]]);
  });

  it("gives up after three busy retries and keeps the key for a manual retry", async () => {
    const submitter = new BookingSubmitter<typeof body>(keys());
    const send = vi.fn().mockRejectedValue(busy(1));
    await expect(submitter.submit(body, send, { sleep: async () => {} })).rejects.toMatchObject({ code: "try_again" });
    expect(send).toHaveBeenCalledTimes(4);
    expect(submitter.keyFor(body)).toBe("key-0000000000000001");
  });

  it("reuses the key when the same body is sent again after a network error", async () => {
    const submitter = new BookingSubmitter<typeof body>(keys());
    const send = vi.fn().mockRejectedValueOnce(networkError()).mockResolvedValueOnce({ id: "b1" });
    await expect(submitter.submit(body, send)).rejects.toMatchObject({ code: "network_error" });
    await submitter.submit(body, send);
    expect(send.mock.calls[0]![1]).toBe(send.mock.calls[1]![1]);
  });

  it("uses a new key when the body changes and after a success", async () => {
    const submitter = new BookingSubmitter<typeof body>(keys());
    const send = vi.fn().mockRejectedValueOnce(taken).mockResolvedValue({ id: "b1" });
    await expect(submitter.submit(body, send)).rejects.toSatisfy(isSlotConflict);
    await submitter.submit({ ...body, start_at: "2026-12-21T05:00:00Z" }, send);
    await submitter.submit({ ...body, start_at: "2026-12-21T05:00:00Z" }, send);
    expect(send.mock.calls.map((call) => call[1])).toEqual(["key-0000000000000001", "key-0000000000000002", "key-0000000000000003"]);
  });

  it("does not retry a slot conflict", async () => {
    const submitter = new BookingSubmitter<typeof body>(keys());
    const send = vi.fn().mockRejectedValue(taken);
    await expect(submitter.submit(body, send)).rejects.toBe(taken);
    expect(send).toHaveBeenCalledTimes(1);
  });
});
