/**
 * `test` for every journey. Import it from here, never from @playwright/test:
 * this one clears the rate limits and fails on CSP violations, console errors
 * and undeclared failed requests.
 */
import { rm } from "node:fs/promises";

import AxeBuilder from "@axe-core/playwright";
import { test as base, expect, type BrowserContext, type BrowserContextOptions, type Page } from "@playwright/test";

import type { Business } from "./api";
import { clearRateLimits, closeRedis } from "./stores";
import { Watch } from "./watch";

interface Fixtures {
  cleanRateLimits: void;
  watch: Watch;
  /** A new, separate browser (own cookies and storage) for one person, watched and recorded. */
  openBrowser: (options?: BrowserContextOptions) => Promise<Page>;
}

export const test = base.extend<Fixtures, { redisConnection: void }>({
  redisConnection: [
    async ({}, provide) => {
      await provide();
      await closeRedis();
    },
    { scope: "worker", auto: true },
  ],

  cleanRateLimits: [
    async ({}, provide) => {
      await clearRateLimits();
      await provide();
    },
    { auto: true },
  ],

  watch: async ({}, provide) => {
    await provide(new Watch());
  },

  openBrowser: async ({ browser, watch }, provide, testInfo) => {
    const contexts: BrowserContext[] = [];
    const videos = testInfo.outputPath("videos");
    await provide(async (options = {}) => {
      const context = await browser.newContext({ ...options, recordVideo: { dir: videos } });
      contexts.push(context);
      await watch.attach(context);
      return context.newPage();
    });
    const problems = watch.problems();
    for (const context of contexts) await context.close(); // also finishes the videos
    if (testInfo.status === testInfo.expectedStatus && !problems.length) await rm(videos, { recursive: true, force: true });
    // After a failed test, unmet declarations are noise: the first failure is the one to read.
    if (testInfo.status === testInfo.expectedStatus) expect(problems, "CSP violations, console errors and undeclared failed requests").toEqual([]);
    else if (problems.length) await testInfo.attach("also-noticed", { body: problems.join("\n"), contentType: "text/plain" });
  },
});

export { expect };

/** No serious or critical accessibility problem on the page as it is now (WCAG and best practices). */
export async function expectAccessible(page: Page, name: string): Promise<void> {
  await test.step(`accessibility: ${name}`, async () => {
    // A half-faded dialog has less contrast than the finished one.
    await page.evaluate(() =>
      Promise.allSettled(
        document.getAnimations().filter((a) => a.effect?.getComputedTiming().iterations !== Infinity).map((a) => a.finished),
      ),
    );
    const { violations } = await new AxeBuilder({ page }).analyze();
    const serious = violations
      .filter((v) => v.impact === "serious" || v.impact === "critical")
      .map((v) => `${v.id} (${v.impact}): ${v.help}\n${v.nodes.map((n) => `    ${n.target.join(" ")}\n    ${n.failureSummary}`).join("\n")}`);
    expect(serious, `serious or critical accessibility problems on ${name}`).toEqual([]);
  });
}

/**
 * Open a page whose form or buttons are in the server's HTML, and wait until
 * React has taken them over (hydration). Before that a click does nothing and
 * typed text is lost; a person is too slow to notice, a test is not.
 */
export async function openPage(page: Page, url: string): Promise<void> {
  await page.goto(url);
  await page.waitForFunction(() => {
    const control = document.querySelector("main button, main input");
    return control !== null && Object.keys(control).some((key) => key.startsWith("__reactProps$"));
  });
  // The props are attached while rendering; refs and effects follow before the next frames.
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

/** Choose a screen in the sidebar and wait for it, so the next step cannot act on the previous one. */
export async function goTo(page: Page, screen: string): Promise<void> {
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: screen }).click();
  await expect(page.getByRole("heading", { level: 1, name: screen })).toBeVisible();
}

/**
 * Log in through the form. The page first asks for a session with the refresh
 * cookie and gets a 401: each test declares that itself.
 */
export async function logIn(page: Page, who: Pick<Business, "email" | "password">): Promise<void> {
  await openPage(page, "/login");
  await page.getByLabel("Email").fill(who.email);
  await page.getByLabel("Password").fill(who.password);
  await page.getByRole("button", { name: "Log in" }).click();
}

export async function expectToday(page: Page): Promise<void> {
  await expect(page.getByRole("heading", { level: 1, name: "Today" })).toBeVisible();
}
