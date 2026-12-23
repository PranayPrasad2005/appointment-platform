import { QueryClient } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createAuthChannel } from "@/lib/api/broadcast";
import { clientStack, fakeServer, json, tenants } from "@/test/fake-api";

import { createSessionController, type SessionController } from "./controller";
import { SessionControllerProvider } from "./provider";
import { RequireSession } from "./require-session";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));

const cleanups: (() => void)[] = [];
afterEach(() => {
  cleanups.splice(0).forEach((fn) => fn());
  replace.mockReset();
});

function makeTab(server: ReturnType<typeof fakeServer>, channelName: string): SessionController {
  const { api, store, refresh } = clientStack(server);
  const channel = createAuthChannel(channelName);
  const controller = createSessionController({ api, store, refresh, queryClient: new QueryClient(), channel });
  cleanups.push(() => {
    controller.dispose();
    channel.close();
  });
  return controller;
}

describe("RequireSession", () => {
  it("shows the page when signed in, and sends the tab to /login when another tab logs out", async () => {
    const server = fakeServer();
    const name = `test-${Math.random()}`;
    const other = makeTab(server, name);
    const here = makeTab(server, name);
    await other.login("owner@example.com", "a long password");
    await other.selectTenant(tenants.A.id);
    await here.restore();

    render(
      <SessionControllerProvider controller={here}>
        <RequireSession fallback={<p>Loading</p>}>{(me) => <p>Signed in to {me.tenant.name}</p>}</RequireSession>
      </SessionControllerProvider>,
    );
    expect(screen.getByText("Signed in to Asha Salon")).toBeInTheDocument();

    await act(() => other.logout());

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/login"));
    expect(screen.queryByText(/Signed in to/)).not.toBeInTheDocument();
  });

  it("sends someone with no business to /create-business", async () => {
    const server = fakeServer();
    server.handle = async () => json(200, { status: "no_business", selection_token: "sel" });
    const controller = makeTab(server, `test-${Math.random()}`);
    await controller.login("ben@example.com", "a long password");
    render(
      <SessionControllerProvider controller={controller}>
        <RequireSession fallback={<p>Loading</p>}>{() => <p>secret</p>}</RequireSession>
      </SessionControllerProvider>,
    );
    expect(screen.queryByText("secret")).not.toBeInTheDocument();
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/create-business"));
  });

  it("sends a signed-out visitor to /login and shows only the fallback", async () => {
    const controller = makeTab(fakeServer(), `test-${Math.random()}`);
    await controller.restore();
    render(
      <SessionControllerProvider controller={controller}>
        <RequireSession fallback={<p>Loading</p>}>{() => <p>secret</p>}</RequireSession>
      </SessionControllerProvider>,
    );
    expect(screen.getByText("Loading")).toBeInTheDocument();
    expect(screen.queryByText("secret")).not.toBeInTheDocument();
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/login"));
  });
});
