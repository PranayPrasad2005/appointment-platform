/**
 * The public booking pages must not load session code: no refresh call, no
 * token store, no session provider. Each of those modules is replaced here by
 * one that throws when imported; importing every /book module still works,
 * which proves none of them depends on the session layer, directly or not.
 */
import { describe, expect, it, vi } from "vitest";

// vi.mock calls are hoisted above the imports, so the helper must be too.
const { forbidden } = vi.hoisted(() => ({
  forbidden: (name: string) => () => {
    throw new Error(`${name} was imported by a public booking page`);
  },
}));

vi.mock("@/lib/api/refresh", forbidden("refresh"));
vi.mock("@/lib/api/token-store", forbidden("token-store"));
vi.mock("@/lib/api/client", forbidden("client"));
vi.mock("@/lib/session/provider", forbidden("session/provider"));
vi.mock("@/lib/session/controller", forbidden("session/controller"));
vi.mock("@/lib/session/me", forbidden("session/me"));

describe("public booking pages", () => {
  it.each([
    ["layout", () => import("./layout")],
    ["booking page", () => import("./[slug]/page")],
    ["booking flow", () => import("./[slug]/booking-flow")],
    ["not found", () => import("./[slug]/not-found")],
    ["manage page", () => import("./[slug]/manage/page")],
    ["manage booking", () => import("./[slug]/manage/manage-booking")],
    ["unsubscribe layout", () => import("../unsubscribe/layout")],
    ["unsubscribe page", () => import("../unsubscribe/page")],
  ])("%s loads without any session code", async (_name, load) => {
    await expect(load()).resolves.toBeDefined();
  });
});
