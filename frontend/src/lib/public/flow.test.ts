import { describe, expect, it } from "vitest";

import { ASHA, BEN, FACIAL, HAIRCUT, SERVICES } from "@/test/public-fixtures";

import type { Details } from "./details-form";
import { bookingBody, flowReducer, INITIAL, restoredState, visibleSteps, type FlowState } from "./flow";

const TIME = { start_at: "2026-12-22T04:30:00Z", end_at: "2026-12-22T05:00:00Z" };
const DETAILS: Details = { name: "Priya", phone: "98765 43210", email: "", note: "" };

function through(...actions: Parameters<typeof flowReducer>[1][]): FlowState {
  return actions.reduce(flowReducer, INITIAL);
}

describe("flowReducer", () => {
  it("goes service -> staff -> time -> details -> review", () => {
    const state = through(
      { type: "service", service: HAIRCUT },
      { type: "staff", staffId: BEN.id },
      { type: "time", time: TIME },
      { type: "details", details: DETAILS },
    );
    expect(state).toMatchObject({ step: "review", serviceId: HAIRCUT.id, staffId: BEN.id, time: TIME, details: DETAILS });
  });

  it("skips the staff step for a one-person service, also going back", () => {
    const atTime = through({ type: "service", service: FACIAL });
    expect(atTime.step).toBe("time");
    expect(visibleSteps(atTime)).toEqual(["service", "time", "details", "review"]);
    expect(flowReducer(atTime, { type: "back" }).step).toBe("service");
  });

  it("defaults to any available person", () => {
    const state = through({ type: "service", service: HAIRCUT }, { type: "staff", staffId: null });
    expect(state.staffId).toBeNull();
  });

  it("clears the time when the service or person changes, never the details", () => {
    const review = through(
      { type: "service", service: HAIRCUT },
      { type: "staff", staffId: ASHA.id },
      { type: "time", time: TIME },
      { type: "details", details: DETAILS },
    );
    const otherPerson = flowReducer(review, { type: "staff", staffId: BEN.id });
    expect(otherPerson).toMatchObject({ time: null, details: DETAILS });
    const otherService = flowReducer(review, { type: "service", service: FACIAL });
    expect(otherService).toMatchObject({ time: null, staffId: null, details: DETAILS });
    const samePerson = flowReducer(review, { type: "staff", staffId: ASHA.id });
    expect(samePerson.time).toEqual(TIME);
  });

  it("a conflict goes back to the time step and keeps service, person and details", () => {
    const review = through(
      { type: "service", service: HAIRCUT },
      { type: "staff", staffId: ASHA.id },
      { type: "time", time: TIME },
      { type: "details", details: DETAILS },
    );
    const state = flowReducer(review, { type: "conflict", notice: "taken" });
    expect(state).toMatchObject({ step: "time", time: null, lostTime: TIME, serviceId: HAIRCUT.id, staffId: ASHA.id, details: DETAILS, notice: "taken" });
    expect(flowReducer(state, { type: "time", time: TIME }).lostTime).toBeNull();
  });

  it("start over forgets everything", () => {
    const state = through({ type: "service", service: HAIRCUT }, { type: "startOver" });
    expect(state).toEqual(INITIAL);
  });
});

describe("bookingBody", () => {
  it("leaves staff_id, email and note out when not given", () => {
    const state = through({ type: "service", service: HAIRCUT }, { type: "staff", staffId: null }, { type: "time", time: TIME }, { type: "details", details: DETAILS });
    expect(bookingBody(state)).toEqual({
      service_id: HAIRCUT.id,
      start_at: TIME.start_at,
      customer: { name: "Priya", phone: "98765 43210" },
    });
  });

  it("is null until every step is done", () => {
    expect(bookingBody(through({ type: "service", service: HAIRCUT }))).toBeNull();
  });
});

describe("restoredState", () => {
  it("rebuilds the review step so the body serialises exactly as saved", () => {
    const details = { ...DETAILS, email: "p@example.com", note: "Window seat" };
    const before = through(
      { type: "service", service: HAIRCUT },
      { type: "staff", staffId: BEN.id },
      { type: "time", time: TIME },
      { type: "details", details },
    );
    const saved = JSON.stringify(bookingBody(before));
    const restored = restoredState(saved, SERVICES, "again")!;
    expect(restored).toMatchObject({ step: "review", staffId: BEN.id, details, notice: "again", time: TIME });
    expect(JSON.stringify(bookingBody(restored))).toBe(saved);
  });

  it("gives up when the service or person is gone, or the text is not a body", () => {
    const body = { service_id: HAIRCUT.id, start_at: TIME.start_at, staff_id: "gone", customer: { name: "P", phone: "1" } };
    expect(restoredState(JSON.stringify(body), SERVICES, "")).toBeNull();
    expect(restoredState(JSON.stringify({ ...body, staff_id: undefined, service_id: "gone" }), SERVICES, "")).toBeNull();
    expect(restoredState("not json", SERVICES, "")).toBeNull();
  });
});
