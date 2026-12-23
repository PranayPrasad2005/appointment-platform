import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { json } from "@/test/fake-api";
import { meFor, renderDashboard, SETTINGS, type Routes } from "@/test/render-dashboard";

import { MembersSection } from "./members-section";

const joined_at = "2026-12-01T20:00:00Z"; // already 2 December in Kolkata
const none = { staff_id: null, staff_name: null };
const ME = { user_id: meFor().user_id, email: "owner@example.com", role: "owner", joined_at, ...none };
const MANAGER = { user_id: "u-manager", email: "manager@example.com", role: "manager", joined_at, ...none };
const STAFF = { user_id: "u-staff", email: "staff@example.com", role: "staff", joined_at, staff_id: "s1", staff_name: "Asha" };
const invitation = { id: "i1", email: "new@example.com", role: "staff", status: "pending", ...none, invited_by_email: ME.email, expires_at: "2026-12-30T00:00:00Z", created_at: joined_at };
const PEOPLE = [
  { id: "s1", name: "Asha", active: true, user_id: "u-staff", service_ids: [] },
  { id: "s2", name: "Ben", active: true, user_id: null, service_ids: [] },
  { id: "s3", name: "Gone", active: false, user_id: null, service_ids: [] },
];

function routes(members: unknown[] = [ME, MANAGER, STAFF], invitations: unknown[] = [invitation]): Routes {
  return {
    "GET /members": () => json(200, members),
    "GET /invitations": () => json(200, invitations),
    "GET /staff": () => json(200, PEOPLE),
    "GET /booking-settings": () => json(200, SETTINGS),
  };
}

const row = async (email: string) => (await screen.findByText(email)).closest("li")!;
const buttons = (element: HTMLElement) => within(element).queryAllByRole("button").map((b) => b.textContent);
async function choose(label: string, option: string) {
  await userEvent.click(screen.getByRole("combobox", { name: label }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

describe("MembersSection", () => {
  it("shows an owner everyone, with actions for everyone but themselves", async () => {
    renderDashboard(<MembersSection />, { routes: routes() });
    expect(buttons(await row(ME.email))).toEqual([]);
    expect(buttons(await row(MANAGER.email))).toEqual(["Change role", "Remove"]);
    expect(buttons(await row(STAFF.email))).toEqual(["Change role", "Remove"]);
    expect(await row(STAFF.email)).toHaveTextContent("Team member: Asha");
    await vi.waitFor(async () => expect(await row(STAFF.email)).toHaveTextContent(/joined Wed, 2 Dec,? 2026/)); // the business's day
    expect(screen.getByText(/You are the only owner/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Leave this business" })).not.toBeInTheDocument();
  });

  it("lets a manager remove staff and handle staff invitations only", async () => {
    const forManager = { ...invitation, id: "i2", email: "boss@example.com", role: "manager" };
    const self = { ...MANAGER, user_id: ME.user_id, email: "me@example.com" };
    renderDashboard(<MembersSection />, { role: "manager", routes: routes([{ ...ME, user_id: "u-owner" }, self, MANAGER, STAFF], [invitation, forManager]) });
    expect(buttons(await row(ME.email))).toEqual([]);
    expect(buttons(await row(MANAGER.email))).toEqual([]);
    expect(buttons(await row(STAFF.email))).toEqual(["Remove"]);
    expect(buttons(await row(invitation.email))).toEqual(["Resend", "Revoke"]);
    expect(buttons(await row(forManager.email))).toEqual([]);
    expect(screen.getByRole("button", { name: "Leave this business" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Invite someone" }));
    await userEvent.click(screen.getByRole("combobox", { name: "Role" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Staff"]);
  });

  it("shows staff only their own access, and asks the API for no lists", async () => {
    const { calls } = renderDashboard(<MembersSection />, { role: "staff", routes: routes() });
    expect(await screen.findByRole("heading", { name: "Your access" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Leave this business" })).toBeInTheDocument();
    expect(calls).toEqual([]);
  });

  it("invites someone for an unlinked team member", async () => {
    const { calls } = renderDashboard(<MembersSection />, { routes: { ...routes(), "POST /invitations": () => json(201, invitation) } });
    await row(ME.email);
    await userEvent.click(screen.getByRole("button", { name: "Invite someone" }));
    await userEvent.type(screen.getByLabelText(/Email/), "ben@example.com");
    await userEvent.click(screen.getByRole("combobox", { name: "Team member" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Nobody yet", "Ben"]);
    await userEvent.click(screen.getByRole("option", { name: "Ben" }));
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    await vi.waitFor(() =>
      expect(calls.find((c) => c.route === "POST /invitations")?.body).toEqual({ email: "ben@example.com", role: "staff", staff_id: "s2" }),
    );
    expect(await screen.findByText("Invitation sent")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("puts a refusal on the email field, and turns the daily limit into hours", async () => {
    let answer = () => json(409, { detail: "this person already belongs to the business", code: "already_member" });
    renderDashboard(<MembersSection />, { routes: { ...routes(), "POST /invitations": () => answer() } });
    await row(ME.email);
    await userEvent.click(screen.getByRole("button", { name: "Invite someone" }));
    await userEvent.type(screen.getByLabelText(/Email/), "staff@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("This person already belongs to the business.")).toBeInTheDocument();
    expect(screen.getByLabelText(/Email/)).toBeInvalid();
    answer = () => json(429, { detail: "too many" }, { "Retry-After": "7300" });
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText(/Try again in about 3 hours/)).toBeInTheDocument();
  });

  it("asks for the password only when making an owner", async () => {
    let answer = () => json(403, { detail: "that password is not right", code: "wrong_password" });
    const { calls } = renderDashboard(<MembersSection />, { routes: { ...routes(), [`PATCH /members/${MANAGER.user_id}`]: () => answer() } });
    await userEvent.click(within(await row(MANAGER.email)).getByRole("button", { name: /Change role/ }));
    expect(screen.queryByLabelText(/Your password/)).not.toBeInTheDocument();
    await choose("Role", "Owner");
    const patches = () => calls.filter((c) => c.route.startsWith("PATCH")).map((c) => c.body);
    await userEvent.click(screen.getByRole("button", { name: "Make owner" }));
    expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
    expect(patches()).toEqual([]);
    await userEvent.type(screen.getByLabelText(/Your password/), "wrong one");
    await userEvent.click(screen.getByRole("button", { name: "Make owner" }));
    expect(await screen.findByText("That password is not right.")).toBeInTheDocument();
    expect(patches()).toEqual([{ role: "owner", current_password: "wrong one" }]); // sent once

    answer = () => json(200, { ...MANAGER, role: "staff" });
    await choose("Role", "Staff");
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Change role" }));
    await vi.waitFor(() => expect(patches().at(-1)).toEqual({ role: "staff" })); // the typed password stays here
  });

  it("removes a member after a confirmation", async () => {
    const { calls } = renderDashboard(<MembersSection />, {
      routes: { ...routes(), [`DELETE /members/${STAFF.user_id}`]: () => new Response(null, { status: 204 }) },
    });
    await userEvent.click(within(await row(STAFF.email)).getByRole("button", { name: /Remove/ }));
    const dialog = screen.getByRole("dialog", { name: "Remove this person?" });
    expect(dialog).toHaveTextContent("Asha stays on your team");
    expect(calls.some((c) => c.route.startsWith("DELETE"))).toBe(false);
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.filter((c) => c.route === "GET /members")).toHaveLength(2); // reloaded
  });

  it("resends and revokes an invitation, and marks an expired one", async () => {
    const { calls } = renderDashboard(<MembersSection />, {
      routes: {
        ...routes(undefined, [{ ...invitation, status: "expired" }]),
        "POST /invitations/i1/resend": () => json(200, invitation),
        "POST /invitations/i1/revoke": () => new Response(null, { status: 204 }),
      },
    });
    expect(await row(invitation.email)).toHaveTextContent("Expired");
    await userEvent.click(screen.getByRole("button", { name: /Resend/ }));
    expect(await screen.findByText("Invitation sent again")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Revoke/ }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Revoke" }));
    await vi.waitFor(() => expect(calls.some((c) => c.route === "POST /invitations/i1/revoke")).toBe(true));
  });
});
