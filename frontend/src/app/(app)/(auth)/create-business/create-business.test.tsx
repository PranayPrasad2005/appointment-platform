import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import { PRODUCT_NAME } from "@/lib/product";
import type { SessionController, SessionState } from "@/lib/session/controller";
import { SessionControllerProvider } from "@/lib/session/provider";
import { meFor } from "@/test/render-dashboard";

import { LoginForm } from "../login/login-form";
import { CreateBusiness } from "./create-business";

const replace = vi.fn();
const router = { replace };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const NO_BUSINESS: SessionState = { status: "no-business", selectionToken: "sel" };
const SIGNED_IN: SessionState = { status: "signed-in", me: meFor("staff") };

function open(state: SessionState, ui = <CreateBusiness />) {
  const listeners = new Set<() => void>();
  let current = state;
  const setState = (next: SessionState) =>
    act(() => {
      current = next;
      for (const listener of listeners) listener();
    });
  const controller = {
    getState: () => current,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    createBusiness: vi.fn<SessionController["createBusiness"]>(async () => {}),
    login: vi.fn(async () => "no-business" as const),
  };
  render(<SessionControllerProvider controller={controller as unknown as SessionController}>{ui}</SessionControllerProvider>);
  return { controller, setState };
}

async function submit(name = "Ben's Barbers") {
  await userEvent.type(screen.getByLabelText("Business name"), name);
  await userEvent.click(screen.getByRole("button", { name: "Create business" }));
}

const refuse = (status: number, code: string, message = "server text") => async () => {
  throw new ApiError({ status, code, message });
};

beforeEach(() => replace.mockClear());

describe("CreateBusiness", () => {
  it("tells someone with no business they can also be invited again, creates it and opens the dashboard", async () => {
    const { controller } = open(NO_BUSINESS);
    expect(screen.getByText(/You do not belong to a business/)).toBeInTheDocument();
    expect(screen.getByText(/invite you again/)).toBeInTheDocument();
    await submit("  Ben's Barbers ");
    expect(controller.createBusiness).toHaveBeenCalledWith("Ben's Barbers");
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/dashboard"));
  });

  it("gives a signed-in user a way back and no talk of invitations", () => {
    open(SIGNED_IN);
    expect(screen.getByRole("link", { name: "Back to your dashboard" })).toHaveAttribute("href", "/dashboard");
    expect(screen.queryByText(/invite you again/)).not.toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("asks for a name before sending anything", async () => {
    const { controller } = open(NO_BUSINESS);
    await userEvent.click(screen.getByRole("button", { name: "Create business" }));
    expect(await screen.findByText("Enter your business name.")).toBeInTheDocument();
    expect(controller.createBusiness).not.toHaveBeenCalled();
  });

  it("with no business, a taken name means an earlier try may have worked: log in again", async () => {
    const { controller } = open(NO_BUSINESS);
    // The first answer is lost on the way; the business exists.
    controller.createBusiness.mockImplementationOnce(refuse(0, "network_error", `Can't reach ${PRODUCT_NAME}.`));
    controller.createBusiness.mockImplementationOnce(refuse(409, "business_name_taken"));
    await submit();
    expect(await screen.findByText(`Can't reach ${PRODUCT_NAME}.`)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Create business" }));
    expect(await screen.findByText("This business may already have been created")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Log in again" })).toHaveAttribute("href", "/login");
    expect(screen.queryByText(`Can't reach ${PRODUCT_NAME}.`)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Business name")).not.toBeInvalid();
    expect(replace).not.toHaveBeenCalled();
  });

  it("signed in, a taken name is an error on the field", async () => {
    const { controller } = open(SIGNED_IN);
    controller.createBusiness.mockImplementationOnce(refuse(409, "business_name_taken", "You already own a business with this name."));
    await submit();
    expect(await screen.findByText("You already own a business with this name.")).toBeInTheDocument();
    expect(screen.getByLabelText("Business name")).toBeInvalid();
    expect(screen.queryByText(/may already have been created/)).not.toBeInTheDocument();
  });

  it("explains the daily limit without counting seconds", async () => {
    const { controller } = open(SIGNED_IN);
    controller.createBusiness.mockImplementationOnce(refuse(429, "rate_limited", "Try again in 80000 seconds."));
    await submit();
    expect(await screen.findByText(/3 businesses a day/)).toBeInTheDocument();
    expect(screen.queryByText(/80000/)).not.toBeInTheDocument();
  });

  it.each([
    [NO_BUSINESS, "reset your password", "/forgot-password"],
    [SIGNED_IN, "Today", "/dashboard"],
  ])("an unconfirmed address: says how to confirm it (%#)", async (state, link, href) => {
    const { controller } = open(state);
    controller.createBusiness.mockImplementationOnce(refuse(403, "email_not_verified"));
    await submit();
    expect(await screen.findByText("Confirm your email address first")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: link })).toHaveAttribute("href", href);
  });

  it("goes to the login page when the login has timed out, or after a reload", async () => {
    const { setState } = open(NO_BUSINESS);
    setState({ status: "signed-out", expired: true });
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/login"));
    expect(screen.queryByLabelText("Business name")).not.toBeInTheDocument();
  });
});

describe("LoginForm", () => {
  it("says why someone is back here, only after a timed-out login", () => {
    const { setState } = open({ status: "signed-out", expired: true }, <LoginForm />);
    expect(screen.getByText("Your login timed out")).toBeInTheDocument();
    setState({ status: "signed-out" });
    expect(screen.queryByText("Your login timed out")).not.toBeInTheDocument();
  });

  it("sends someone with no business to create one", async () => {
    open({ status: "signed-out" }, <LoginForm />);
    await userEvent.type(screen.getByLabelText("Email"), "ben@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "a long password");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/create-business"));
  });
});
