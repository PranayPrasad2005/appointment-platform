import { screen, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { PublicProviders } from "@/lib/public/providers";
import { json } from "@/test/fake-api";
import { stubFetch, type Routes } from "@/test/stub-fetch";

import { Unsubscribe } from "./unsubscribe";

const TOKEN = "tok_unsubscribe_0123456789";
const NAMED = () => json(200, { business_name: "Asha Salon" });

function setup(routes: Routes, hash = `#t=${TOKEN}`) {
  window.history.replaceState(null, "", `/unsubscribe${hash}`);
  const calls = stubFetch(routes);
  render(<Unsubscribe />, { wrapper: PublicProviders });
  return { calls, user: userEvent.setup() };
}

describe("Unsubscribe", () => {
  it("changes nothing until the button is pressed, and sends the token only in bodies", async () => {
    const { calls, user } = setup({ "POST /unsubscribe/check": NAMED, "POST /unsubscribe": NAMED });
    expect(await screen.findByRole("heading", { name: "Unsubscribe from Asha Salon?" })).toBeInTheDocument();
    expect(calls.map((c) => c.route)).toEqual(["POST /unsubscribe/check"]);

    await user.click(screen.getByRole("button", { name: "Unsubscribe" }));
    expect(await screen.findByRole("heading", { name: "You are unsubscribed" })).toBeInTheDocument();
    expect(calls.map((c) => c.route)).toEqual(["POST /unsubscribe/check", "POST /unsubscribe"]);
    expect(calls.every((c) => (c.body as { token: string }).token === TOKEN && c.search === "")).toBe(true);
  });

  it("explains a broken link without calling the API", async () => {
    const { calls } = setup({}, "");
    expect(await screen.findByText(/This link doesn.t work/)).toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });

  it("explains a link the API refuses", async () => {
    setup({ "POST /unsubscribe/check": () => json(400, { detail: "invalid or expired link", code: "invalid_link" }) });
    expect(await screen.findByText(/This link doesn.t work/)).toBeInTheDocument();
  });

  it("keeps the button when confirming fails, so it can be tried again", async () => {
    let tries = 0;
    const { user } = setup({
      "POST /unsubscribe/check": NAMED,
      "POST /unsubscribe": () => (tries++ ? NAMED() : json(429, { detail: "too many" }, { "Retry-After": "9" })),
    });
    await user.click(await screen.findByRole("button", { name: "Unsubscribe" }));
    expect(await screen.findByText(/Try again in 9 seconds/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Unsubscribe" }));
    expect(await screen.findByRole("heading", { name: "You are unsubscribed" })).toBeInTheDocument();
  });
});
