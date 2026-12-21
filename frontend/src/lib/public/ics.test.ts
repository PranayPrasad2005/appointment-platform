import { describe, expect, it } from "vitest";

import { buildIcs, escapeText, foldLine } from "./ics";

const NOW = new Date("2026-12-21T03:00:00Z");

function lines(text: string): string[] {
  return text.replace(/\r\n /g, "").split("\r\n");
}

describe("buildIcs", () => {
  it("writes a Kolkata booking in Kolkata time with a +0530 VTIMEZONE", () => {
    const text = buildIcs(
      { uid: "b1", start: "2026-12-22T04:30:00Z", end: "2026-12-22T05:00:00Z", timezone: "Asia/Kolkata", summary: "Haircut at Asha Salon" },
      NOW,
    );
    const all = lines(text);
    expect(all).toContain("TZID:Asia/Kolkata");
    expect(all).toContain("TZOFFSETTO:+0530");
    expect(all).toContain("DTSTART;TZID=Asia/Kolkata:20261222T100000");
    expect(all).toContain("DTEND;TZID=Asia/Kolkata:20261222T103000");
    expect(all).toContain("DTSTAMP:20261221T030000Z");
    expect(all).toContain("UID:b1@hourloom");
    expect(text.endsWith("\r\n")).toBe(true);
  });

  it("uses London summer time (+0100) in July and GMT (+0000) in January", () => {
    const summer = lines(buildIcs({ uid: "s", start: "2026-07-01T09:00:00Z", end: "2026-07-01T10:00:00Z", timezone: "Europe/London", summary: "x" }, NOW));
    expect(summer).toContain("TZOFFSETTO:+0100");
    expect(summer).toContain("DTSTART;TZID=Europe/London:20260701T100000");
    const winter = lines(buildIcs({ uid: "w", start: "2027-01-15T09:00:00Z", end: "2027-01-15T10:00:00Z", timezone: "Europe/London", summary: "x" }, NOW));
    expect(winter).toContain("TZOFFSETTO:+0000");
    expect(winter).toContain("DTSTART;TZID=Europe/London:20270115T090000");
  });

  it("falls back to UTC times when the clocks change during the booking", () => {
    // London, 25 Oct 2026: 01:30 BST to 01:30 GMT is one real hour across the change.
    const all = lines(buildIcs({ uid: "c", start: "2026-10-25T00:30:00Z", end: "2026-10-25T01:30:00Z", timezone: "Europe/London", summary: "x" }, NOW));
    expect(all).not.toContain("BEGIN:VTIMEZONE");
    expect(all).toContain("DTSTART:20261025T003000Z");
    expect(all).toContain("DTEND:20261025T013000Z");
  });

  it("does not depend on the device's zone (tests run in Los Angeles)", () => {
    const all = lines(buildIcs({ uid: "k", start: "2026-12-21T19:00:00Z", end: "2026-12-21T19:30:00Z", timezone: "Asia/Kolkata", summary: "x" }, NOW));
    expect(all).toContain("DTSTART;TZID=Asia/Kolkata:20261222T003000");
  });
});

describe("text and folding", () => {
  it("escapes commas, semicolons, backslashes and newlines", () => {
    expect(escapeText("a, b; c\\d\ne")).toBe("a\\, b\\; c\\\\d\\ne");
  });

  it("folds at 75 octets without splitting a character", () => {
    const line = `SUMMARY:${"₹".repeat(40)}`; // 3 octets each
    const folded = foldLine(line);
    for (const part of folded.split("\r\n")) expect(new TextEncoder().encode(part).length).toBeLessThanOrEqual(75);
    expect(folded.replace(/\r\n /g, "")).toBe(line);
  });
});
