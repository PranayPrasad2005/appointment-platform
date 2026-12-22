/**
 * The safety net itself. Every other test relies on Watch to fail on CSP
 * violations, console errors and undeclared failed requests, so these tests
 * cause each one on purpose, with a Watch of their own, and check it is seen.
 */
import type { Page } from "@playwright/test";

import { API_URL } from "./support/env";
import { expect, test } from "./support/fixtures";
import { Watch } from "./support/watch";

async function loginPage(page: Page): Promise<Watch> {
  const watch = new Watch();
  await watch.attach(page.context());
  await page.goto("/login");
  await expect(page.getByRole("button", { name: "Log in" })).toBeVisible();
  await expect.poll(() => watch.problems().join()).toContain("POST /auth/refresh 401"); // undeclared: reported
  watch.expectFailure("POST", "/auth/refresh", 401);
  expect(watch.problems()).toEqual([]); // declared: quiet, console error included
  return watch;
}

test("an injected inline script is blocked by the CSP and reported", async ({ page }) => {
  const watch = await loginPage(page);
  const ran = await page.evaluate(() => {
    const script = document.createElement("div");
    script.innerHTML = `<img src="/nothing-here.png" onerror="window.injected = true">`;
    document.body.append(script);
    return new Promise((resolve) => setTimeout(() => resolve("injected" in window), 500));
  });
  expect(ran).toBe(false);
  await expect.poll(() => watch.problems().join("\n")).toMatch(/CSP violation on .*\/login: script-src-attr blocked inline/);
});

test("console errors and uncaught exceptions are reported", async ({ page }) => {
  const watch = await loginPage(page);
  await page.evaluate(() => {
    console.error("something broke");
    setTimeout(() => {
      throw new Error("nobody caught this");
    });
  });
  await expect.poll(() => watch.problems().join("\n")).toContain("something broke");
  await expect.poll(() => watch.problems().join("\n")).toContain("nobody caught this");
});

test("a failed request matches only its own method, path and status", async ({ page }) => {
  const watch = await loginPage(page);
  await page.evaluate((api) => fetch(`${api}/public/no-such-business`), API_URL);
  const undeclared = "Undeclared failed request: GET /public/no-such-business 404";
  await expect.poll(() => watch.problems()).toContain(undeclared);

  watch.expectFailure("POST", "/public/no-such-business", 404); // another method
  watch.expectFailure("GET", "/public/no-such", 404); // another path
  watch.expectFailure("GET", "/public/no-such-business", 409); // another status
  expect(watch.problems()).toContain(undeclared);
  expect(watch.problems().filter((p) => p.startsWith("Declared failure never happened"))).toHaveLength(3);
});
