import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PRODUCT_NAME } from "@/lib/product";
import { ATTEMPT_TTL_MS, attemptKey } from "@/lib/public/attempt-store";
import { json } from "@/test/fake-api";
import { ASHA, availability, created, HAIRCUT, INFO, NOW, route, SERVICES, slot, SLUG } from "@/test/public-fixtures";
import { stubFetch, type Call, type Routes } from "@/test/stub-fetch";

import { BookingFlow, CONFLICT_NOTICE, RESTORED_NOTICE } from "./booking-flow";

const TEN = slot("2026-12-22", "10:00");
const TWO = slot("2026-12-22", "14:00");
const SIX = slot("2026-12-22", "18:00");
const LATER = slot("2027-01-05", "11:00");

function setup(extra: Routes = {}, info = INFO) {
  const calls = stubFetch({
    [`GET ${route("/availability")}`]: availability([TEN, TWO, SIX, LATER]),
    [`POST ${route("/bookings")}`]: (call) => json(201, created(slotAt(call))),
    ...extra,
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BookingFlow slug={SLUG} info={info} services={SERVICES} />
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup() };
}

function slotAt(call: Call) {
  const start = (call.body as { start_at: string }).start_at;
  return [TEN, TWO, SIX, LATER].find((s) => s.start_at === start)!;
}

const posts = (calls: Call[]) => calls.filter((c) => c.route === `POST ${route("/bookings")}`);
const availabilityCalls = (calls: Call[]) => calls.filter((c) => c.route === `GET ${route("/availability")}`);

async function toDetails(user: ReturnType<typeof userEvent.setup>, time = "10:00 am") {
  await user.click(screen.getByRole("button", { name: /Haircut/ }));
  await user.click(screen.getByRole("button", { name: /Any available/ }));
  await user.click(await screen.findByRole("button", { name: time }));
  await screen.findByRole("heading", { name: "Your details" });
}

async function fillAndReview(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText(/^Name/), "Priya");
  await user.type(screen.getByLabelText(/^Phone/), "98765 43210");
  await user.click(screen.getByRole("button", { name: "Continue" }));
  await screen.findByRole("heading", { name: "Check and confirm" });
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  sessionStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("BookingFlow", () => {
  it("books with any available person, a key in the header and no staff_id, then shows the manage link", async () => {
    const { calls, user } = setup();
    await toDetails(user);
    // One request covers the first 14 days, in the business's dates.
    expect(new URLSearchParams(availabilityCalls(calls)[0]!.search).toString()).toBe(
      `service_id=${HAIRCUT.id}&from=2026-12-21&to=2027-01-03`,
    );
    await fillAndReview(user);
    expect(screen.getByText("Any available")).toBeInTheDocument();
    expect(screen.getByText(/Kolkata time/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));

    await screen.findByRole("heading", { name: "You’re booked" });
    const [post] = posts(calls);
    expect(post!.body).toEqual({ service_id: HAIRCUT.id, start_at: TEN.start_at, customer: { name: "Priya", phone: "98765 43210" } });
    expect(post!.headers["idempotency-key"]).toMatch(/^[0-9a-f-]{36}$/);
    expect(screen.getByLabelText("Manage link")).toHaveValue(created(TEN).manage_url);
    expect(screen.getByText("Save the link above")).toBeInTheDocument(); // no email address was typed
    expect(screen.getByText(/WhatsApp confirmations are coming soon/)).toBeInTheDocument();
    expect(sessionStorage.getItem(attemptKey(SLUG))).toBeNull();
  });

  it.each([true, false])("promises a confirmation email only if the business can send one (%s)", async (can) => {
    const { user } = setup({}, { ...INFO, emails_customers: can });
    await toDetails(user);
    expect(screen.queryByText(/For your confirmation/) !== null).toBe(can);
    await user.type(screen.getByLabelText(/^Email/), "priya@example.com");
    await fillAndReview(user);
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    await screen.findByRole("heading", { name: "You’re booked" });
    expect(screen.queryByText("A confirmation email is on its way") !== null).toBe(can);
    expect(screen.queryByText("priya@example.com") !== null).toBe(can);
    expect(screen.queryByText("Save the link above") !== null).toBe(!can);
  });

  it("skips the person step for a one-person service", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: /Facial/ }));
    expect(await screen.findByRole("heading", { name: "Choose a date and time" })).toHaveFocus();
    expect(screen.getByText(/Step 2 of 4/)).toBeInTheDocument();
  });

  it("sends staff_id when a person is chosen", async () => {
    const { calls, user } = setup();
    await user.click(screen.getByRole("button", { name: /Haircut/ }));
    await user.click(screen.getByRole("button", { name: ASHA.name }));
    await screen.findByRole("button", { name: "10:00 am" });
    expect(new URLSearchParams(availabilityCalls(calls)[0]!.search).get("staff_id")).toBe(ASHA.id);
  });

  it("disables days without times, picks the first open day and groups times by part of day", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: /Haircut/ }));
    await user.click(screen.getByRole("button", { name: /Any available/ }));
    const today = await screen.findByRole("radio", { name: "Monday, 21 December, no open times" });
    expect(today).toBeDisabled();
    expect(screen.getByRole("radio", { name: "Tuesday, 22 December" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("group", { name: "Morning" })).toHaveTextContent("10:00 am");
    expect(screen.getByRole("group", { name: "Afternoon" })).toHaveTextContent("2:00 pm");
    expect(screen.getByRole("group", { name: "Evening" })).toHaveTextContent("6:00 pm");
  });

  it("loads later dates up to the horizon, then stops offering more", async () => {
    const { calls, user } = setup();
    await user.click(screen.getByRole("button", { name: /Haircut/ }));
    await user.click(screen.getByRole("button", { name: /Any available/ }));
    await user.click(await screen.findByRole("button", { name: "Later dates" }));
    await screen.findByRole("button", { name: "11:00 am" });
    // Horizon 20 days: the last bookable date is 10 Jan.
    expect(new URLSearchParams(availabilityCalls(calls).at(-1)!.search).get("from")).toBe("2027-01-04");
    expect(new URLSearchParams(availabilityCalls(calls).at(-1)!.search).get("to")).toBe("2027-01-10");
    expect(screen.queryByRole("button", { name: "Later dates" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Earlier dates" })).toBeInTheDocument();
  });

  it("moves between open days with the arrow keys", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: /Haircut/ }));
    await user.click(screen.getByRole("button", { name: /Any available/ }));
    await user.click(await screen.findByRole("button", { name: "Later dates" }));
    const day = await screen.findByRole("radio", { name: "Tuesday, 5 January" });
    day.focus();
    await user.keyboard("{Home}");
    expect(day).toHaveFocus(); // the only open day in this window
  });

  it("after 409 slot_taken refreshes the times, keeps the details and books another time with a new key", async () => {
    let first = true;
    const { calls, user } = setup({
      [`POST ${route("/bookings")}`]: (call) => {
        if (first) {
          first = false;
          return json(409, { detail: "that time was just booked by someone else", code: "slot_taken" });
        }
        return json(201, created(slotAt(call)));
      },
    });
    await toDetails(user);
    await fillAndReview(user);
    const before = availabilityCalls(calls).length;
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));

    expect(await screen.findByText(CONFLICT_NOTICE)).toBeInTheDocument();
    await waitFor(() => expect(availabilityCalls(calls).length).toBeGreaterThan(before));
    await user.click(await screen.findByRole("button", { name: "2:00 pm" }));
    expect(screen.getByLabelText(/^Name/)).toHaveValue("Priya");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(await screen.findByRole("button", { name: "Confirm booking" }));
    await screen.findByRole("heading", { name: "You’re booked" });

    const [taken, booked] = posts(calls);
    expect((booked!.body as { start_at: string }).start_at).toBe(TWO.start_at);
    expect(booked!.headers["idempotency-key"]).not.toBe(taken!.headers["idempotency-key"]);
  });

  /** Books on 22 Dec at 2:00 pm after 21 Dec has times too; that time is lost, and `left` is what remains. */
  async function loseTwoOClock(left: ReturnType<typeof slot>[]) {
    let taken = false;
    const { calls, user } = setup({
      [`GET ${route("/availability")}`]: (call) => availability(taken ? left : [TODAY, TWO, SIX])(call),
      [`POST ${route("/bookings")}`]: () => {
        taken = true;
        return json(409, { detail: "that time was just booked by someone else", code: "slot_taken" });
      },
    });
    await user.click(screen.getByRole("button", { name: /Haircut/ }));
    await user.click(screen.getByRole("button", { name: /Any available/ }));
    await user.click(await screen.findByRole("radio", { name: "Tuesday, 22 December" }));
    await user.click(screen.getByRole("button", { name: "2:00 pm" }));
    await fillAndReview(user);
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    await screen.findByText(CONFLICT_NOTICE);
    expect(screen.queryByRole("button", { name: "2:00 pm" })).not.toBeInTheDocument(); // never the stale list
    return { calls, user };
  }
  const TODAY = slot("2026-12-21", "11:00");

  it("after a conflict stays on the chosen day, with its remaining times", async () => {
    await loseTwoOClock([TODAY, SIX]);
    expect(await screen.findByRole("radio", { name: "Tuesday, 22 December" })).toBeChecked();
    expect(screen.getByRole("button", { name: "6:00 pm" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "2:00 pm" })).not.toBeInTheDocument();
  });

  it("after a conflict says so when the chosen day is now full, and lets the customer pick another", async () => {
    const { user } = await loseTwoOClock([TODAY]);
    expect(await screen.findByText("No times left on Tuesday, 22 December")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Tuesday, 22 December, no open times" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "11:00 am" })).not.toBeInTheDocument(); // not moved unasked
    const monday = screen.getByRole("radio", { name: "Monday, 21 December" });
    expect(monday).not.toBeChecked();
    expect(monday).toHaveAttribute("tabindex", "0"); // reachable with the keyboard
    await user.click(monday);
    expect(screen.queryByText(/No times left/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "11:00 am" }));
    expect(screen.getByLabelText(/^Name/)).toHaveValue("Priya");
  });

  it("on 429 says when to try again and disables Confirm", async () => {
    const { user } = setup({
      [`POST ${route("/bookings")}`]: () => json(429, { detail: "too many requests" }, { "Retry-After": "30" }),
    });
    await toDetails(user);
    await fillAndReview(user);
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    expect(await screen.findByText("Too many attempts. Try again in 30 seconds.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm booking" })).toBeDisabled();
  });

  it("on 503 try_again waits for Retry-After and retries with the same key", async () => {
    let busy = true;
    const { calls, user } = setup({
      [`POST ${route("/bookings")}`]: (call) => {
        if (busy) {
          busy = false;
          return json(503, { detail: "please try again", code: "try_again" }, { "Retry-After": "0" });
        }
        return json(201, created(slotAt(call)));
      },
    });
    await toDetails(user);
    await fillAndReview(user);
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    await screen.findByRole("heading", { name: "You’re booked" });
    const [a, b] = posts(calls);
    expect(a!.headers["idempotency-key"]).toBe(b!.headers["idempotency-key"]);
  });

  it("keeps the key after a network error, and Confirm again reuses it", async () => {
    let down = true;
    const { calls, user } = setup({
      [`POST ${route("/bookings")}`]: (call) => {
        if (down) {
          down = false;
          throw new TypeError("Failed to fetch");
        }
        return json(201, created(slotAt(call)));
      },
    });
    await toDetails(user);
    await fillAndReview(user);
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    expect(await screen.findByText(new RegExp(`Can't reach ${PRODUCT_NAME}`))).toBeInTheDocument();
    expect(sessionStorage.getItem(attemptKey(SLUG))).not.toBeNull();
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    await screen.findByRole("heading", { name: "You’re booked" });
    const [a, b] = posts(calls);
    expect(a!.headers["idempotency-key"]).toBe(b!.headers["idempotency-key"]);
  });

  it("after a reload restores an unfinished attempt at review and sends the same key", async () => {
    const body = { service_id: HAIRCUT.id, start_at: TEN.start_at, customer: { name: "Priya", phone: "98765 43210" } };
    sessionStorage.setItem(
      attemptKey(SLUG),
      JSON.stringify({ key: "saved-key-0123456789", body: JSON.stringify(body), savedAt: NOW.getTime() - 60_000 }),
    );
    const { calls, user } = setup();
    expect(await screen.findByText(RESTORED_NOTICE)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    await screen.findByRole("heading", { name: "You’re booked" });
    expect(posts(calls)[0]!.headers["idempotency-key"]).toBe("saved-key-0123456789");
    expect(posts(calls)[0]!.body).toEqual(body);
  });

  it("discards an attempt older than 30 minutes", async () => {
    const body = { service_id: HAIRCUT.id, start_at: TEN.start_at, customer: { name: "Priya", phone: "98765 43210" } };
    sessionStorage.setItem(
      attemptKey(SLUG),
      JSON.stringify({ key: "saved-key-0123456789", body: JSON.stringify(body), savedAt: NOW.getTime() - ATTEMPT_TTL_MS - 1 }),
    );
    setup();
    expect(await screen.findByRole("heading", { name: "Choose a service" })).toBeInTheDocument();
    expect(screen.queryByText(RESTORED_NOTICE)).not.toBeInTheDocument();
    expect(sessionStorage.getItem(attemptKey(SLUG))).toBeNull();
  });

  it("Start over clears the saved attempt and the details", async () => {
    let down = true;
    const { user } = setup({
      [`POST ${route("/bookings")}`]: (call) => {
        if (down) {
          down = false;
          throw new TypeError("Failed to fetch");
        }
        return json(201, created(slotAt(call)));
      },
    });
    await toDetails(user);
    await fillAndReview(user);
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    await screen.findByText(new RegExp(`Can't reach ${PRODUCT_NAME}`));
    await user.click(screen.getByRole("button", { name: "Start over" }));
    expect(await screen.findByRole("heading", { name: "Choose a service" })).toBeInTheDocument();
    expect(sessionStorage.getItem(attemptKey(SLUG))).toBeNull();
    await toDetails(user);
    expect(screen.getByLabelText(/^Name/)).toHaveValue("");
  });

  it("puts invalid_phone on the phone field", async () => {
    const { user } = setup({
      [`POST ${route("/bookings")}`]: () => json(422, { detail: "enter a valid phone number, with the country code", code: "invalid_phone" }),
    });
    await toDetails(user);
    await fillAndReview(user);
    await user.click(screen.getByRole("button", { name: "Confirm booking" }));
    await screen.findByRole("heading", { name: "Your details" });
    expect(await screen.findByText("Enter a valid phone number, with the country code.")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Phone/)).toHaveAttribute("aria-invalid", "true");
  });

  it("shows the business's calling code until the customer types their own", async () => {
    const { user } = setup();
    await toDetails(user);
    expect(screen.getByText("+91")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^Phone/), "+44 7700 900123");
    expect(screen.queryByText("+91")).not.toBeInTheDocument();
  });

  it("shows the unavailable page when the business switches booking off mid-flow", async () => {
    const { user } = setup({
      [`GET ${route("/availability")}`]: () => json(404, { detail: "booking page not found", code: "not_found" }),
    });
    await user.click(screen.getByRole("button", { name: /Haircut/ }));
    await user.click(screen.getByRole("button", { name: /Any available/ }));
    expect(await screen.findByRole("heading", { name: "This booking page isn’t available" })).toBeInTheDocument();
  });
});
