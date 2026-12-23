import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { SessionController } from "@/lib/session/controller";
import { SessionControllerProvider } from "@/lib/session/provider";
import { json } from "@/test/fake-api";
import { renderDashboard } from "@/test/render-dashboard";

import { AppShell } from "./app-shell";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: vi.fn() }), usePathname: () => "/dashboard/team/123" }));

function fakeController(): SessionController {
  return {
    getState: () => ({ status: "loading" }),
    subscribe: () => () => {},
    restore: vi.fn(),
    login: vi.fn(),
    selectTenant: vi.fn(),
    switchTenant: vi.fn().mockResolvedValue(undefined),
    createBusiness: vi.fn(),
    logout: vi.fn().mockResolvedValue(undefined),
    acceptInvitationWithPassword: vi.fn(),
    leaveBusiness: vi.fn(),
    reloadMe: vi.fn(),
    dispose: vi.fn(),
  };
}

const tenants = [
  { id: "aaaaaaaa-0000-4000-8000-000000000001", name: "Asha Salon", role: "owner" },
  { id: "bbbbbbbb-0000-4000-8000-000000000002", name: "Bloom Clinic", role: "staff" },
];

describe("AppShell", () => {
  it("names the business and role, and marks the current section", async () => {
    renderDashboard(
      <SessionControllerProvider controller={fakeController()}>
        <AppShell>
          <p>page</p>
        </AppShell>
      </SessionControllerProvider>,
      { routes: { "GET /auth/tenants": () => json(200, tenants) } },
    );
    expect(screen.getAllByText("Asha Salon").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Owner").length).toBeGreaterThan(0);
    // /dashboard/team/123 is inside Team.
    const current = screen.getAllByRole("link", { current: "page" });
    expect(current.map((link) => link.textContent)).toContain("Team");
  });

  it("hides Customers from staff, whom the API refuses", async () => {
    renderDashboard(
      <SessionControllerProvider controller={fakeController()}>
        <AppShell>
          <p>page</p>
        </AppShell>
      </SessionControllerProvider>,
      { role: "staff", routes: { "GET /auth/tenants": () => json(200, tenants) } },
    );
    expect(screen.getAllByRole("link", { name: "Calendar" }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("link", { name: "Customers" })).not.toBeInTheDocument();
  });

  it("switches business from the user menu, leaving the current page first", async () => {
    const controller = fakeController();
    renderDashboard(
      <SessionControllerProvider controller={controller}>
        <AppShell>
          <p>page</p>
        </AppShell>
      </SessionControllerProvider>,
      { routes: { "GET /auth/tenants": () => json(200, tenants) } },
    );
    await userEvent.click(screen.getByRole("button", { name: /Account and businesses/ }));
    await userEvent.click(await screen.findByRole("menuitem", { name: /Bloom Clinic/ }));
    await waitFor(() => expect(controller.switchTenant).toHaveBeenCalledWith(tenants[1]!.id));
    expect(push).toHaveBeenCalledWith("/dashboard");
    // The current business is not offered as a switch target.
    expect(screen.queryByRole("menuitem", { name: /Asha Salon/ })).not.toBeInTheDocument();
  });

  it("offers no switcher with a single business, but still creating one", async () => {
    const { calls } = renderDashboard(
      <SessionControllerProvider controller={fakeController()}>
        <AppShell>
          <p>page</p>
        </AppShell>
      </SessionControllerProvider>,
      { routes: { "GET /auth/tenants": () => json(200, tenants.slice(0, 1)) } },
    );
    await waitFor(() => expect(calls.some((call) => call.route === "GET /auth/tenants")).toBe(true));
    await userEvent.click(screen.getByRole("button", { name: /Account and businesses/ }));
    expect(await screen.findByRole("menuitem", { name: /Log out/ })).toBeInTheDocument();
    expect(screen.queryByText("Switch business")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("menuitem", { name: "Create a business" }));
    expect(push).toHaveBeenCalledWith("/create-business");
  });

  it("offers staff to create a business too, also in the phone's More sheet", async () => {
    push.mockClear();
    renderDashboard(
      <SessionControllerProvider controller={fakeController()}>
        <AppShell>
          <p>page</p>
        </AppShell>
      </SessionControllerProvider>,
      { role: "staff", routes: { "GET /auth/tenants": () => json(200, tenants.slice(0, 1)) } },
    );
    await userEvent.click(screen.getByRole("button", { name: "More" }));
    await userEvent.click(await screen.findByRole("button", { name: "Create a business" }));
    expect(push).toHaveBeenCalledWith("/create-business");
  });
});
