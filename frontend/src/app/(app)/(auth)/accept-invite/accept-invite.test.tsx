import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import type { SessionController, SessionState } from "@/lib/session/controller";
import { SessionControllerProvider } from "@/lib/session/provider";
import { json } from "@/test/fake-api";
import { meFor } from "@/test/render-dashboard";
import { stubFetch, type Routes } from "@/test/stub-fetch";

import { AcceptInvite } from "./accept-invite";

const replace = vi.fn();
const router = { replace };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const LOOKUP = { business_name: "Asha Salon", email: "ravi@example.com", role: "staff", has_account: false };
const signedInAs = (email: string): SessionState => ({ status: "signed-in", me: { ...meFor(), email } });

function open(state: SessionState, routes: Routes = {}, lookup: () => Response = () => json(200, LOOKUP)) {
  const calls = stubFetch({ "POST /auth/invitations/lookup": lookup, ...routes });
  const listeners = new Set<(s: SessionState) => void>();
  let current = state;
  const setState = (next: SessionState) =>
    act(() => {
      current = next;
      for (const listener of listeners) listener(next);
    });
  const controller = {
    getState: () => current,
    subscribe: (listener: (s: SessionState) => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    logout: vi.fn(async () => setState({ status: "signed-out" })),
    switchTenant: vi.fn(async () => {}),
    acceptInvitationWithPassword: vi.fn(async (_token: string, _password: string, onAccepted: () => void) => onAccepted()),
  };
  render(
    <SessionControllerProvider controller={controller as unknown as SessionController}>
      <AcceptInvite />
    </SessionControllerProvider>,
  );
  return { calls, controller, setState };
}

beforeEach(() => {
  replace.mockClear();
  window.history.replaceState(null, "", "/accept-invite#token=secret-token");
});

describe("AcceptInvite", () => {
  it("takes the token out of the address and sends it only in the body", async () => {
    const { calls } = open({ status: "signed-out" });
    await screen.findByRole("heading", { name: "Join Asha Salon" });
    expect(window.location.href).not.toContain("secret-token");
    expect(calls.map((c) => [c.route, c.search, c.body])).toContainEqual(["POST /auth/invitations/lookup", "", { token: "secret-token" }]);
  });

  it("creates an account with a password, then points to the login page", async () => {
    const { calls } = open({ status: "signed-out" }, { "POST /auth/invitations/accept-new": () => json(201, { detail: "ok" }) });
    expect(await screen.findByLabelText("Email")).toHaveValue("ravi@example.com");
    expect(screen.getByLabelText("Email")).toHaveAttribute("readonly");
    expect(document.querySelector("form")).toHaveAttribute("method", "post");
    await userEvent.type(screen.getByLabelText("New password"), "a quiet loom at dawn");
    await userEvent.type(screen.getByLabelText("Type it again"), "a quiet loom at dawn");
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    expect(await screen.findByRole("heading", { name: "You have joined the team" })).toBeInTheDocument();
    expect(calls.at(-1)?.body).toEqual({ token: "secret-token", password: "a quiet loom at dawn" });
    expect(screen.getByRole("link", { name: "Log in" })).toHaveAttribute("href", "/login");
  });

  it("asks for the existing password if an account appeared meanwhile", async () => {
    open({ status: "signed-out" }, { "POST /auth/invitations/accept-new": () => json(409, { detail: "x", code: "account_exists" }) });
    await userEvent.type(await screen.findByLabelText("New password"), "a quiet loom at dawn");
    await userEvent.type(screen.getByLabelText("Type it again"), "a quiet loom at dawn");
    await userEvent.click(screen.getByRole("button", { name: "Create account and join" }));
    expect(await screen.findByRole("button", { name: "Log in and accept" })).toBeInTheDocument();
  });

  it("logs an existing account in and accepts, with help for a forgotten password", async () => {
    const { controller, setState } = open({ status: "signed-out" }, {}, () => json(200, { ...LOOKUP, has_account: true }));
    const forgot = await screen.findByRole("link", { name: "Forgot your password?" });
    expect(forgot).toHaveAttribute("href", "/forgot-password");
    expect(screen.getByText(/open the invitation email again/)).toBeInTheDocument();

    controller.acceptInvitationWithPassword.mockRejectedValueOnce(new ApiError({ status: 403, code: "wrong_password", message: "That password is not right." }));
    await userEvent.type(screen.getByLabelText("Password"), "my old password");
    await userEvent.click(screen.getByRole("button", { name: "Log in and accept" }));
    expect(await screen.findByText("That password is not right.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Log in and accept" }));
    expect(controller.acceptInvitationWithPassword).toHaveBeenLastCalledWith("secret-token", "my old password", expect.any(Function));
    expect(replace).not.toHaveBeenCalled();
    setState(signedInAs("ravi@example.com"));
    expect(replace).toHaveBeenCalledWith("/dashboard");
  });

  it("accepts with one press when logged in as the invited address, whatever its case", async () => {
    const tenant = { id: "t-new", name: "Asha Salon", role: "staff" };
    const { calls, controller } = open(signedInAs("Ravi@Example.com"), { "POST /auth/invitations/accept": () => json(200, tenant) });
    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));
    await vi.waitFor(() => expect(controller.switchTenant).toHaveBeenCalledWith("t-new"));
    expect(calls.at(-1)?.body).toEqual({ token: "secret-token" });
    expect(replace).toHaveBeenCalledWith("/dashboard");
  });

  it("refuses another account, and continues after logging out", async () => {
    const { controller } = open(signedInAs("someone@example.com"));
    expect(await screen.findByRole("heading", { name: "This invitation is for someone else" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept invitation" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Log out and continue" }));
    expect(controller.logout).toHaveBeenCalled();
    expect(await screen.findByLabelText("New password")).toBeInTheDocument();
  });

  it.each([
    ["invalid_invitation", 400, "This invitation does not work"],
    ["already_member", 409, "You already belong to this business"],
  ])("explains %s", async (code, status, title) => {
    open(signedInAs("ravi@example.com"), { "POST /auth/invitations/accept": () => json(status, { detail: "x", code }) });
    await userEvent.click(await screen.findByRole("button", { name: "Accept invitation" }));
    expect(await screen.findByRole("heading", { name: title })).toBeInTheDocument();
  });

  it("says so when the link is expired or has no token", async () => {
    open({ status: "signed-out" }, {}, () => json(400, { detail: "x", code: "invalid_invitation" }));
    expect(await screen.findByRole("heading", { name: "This invitation does not work" })).toBeInTheDocument();
  });
});
