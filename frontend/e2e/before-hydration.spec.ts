/**
 * Forms before (or without) React. Until the page's JavaScript has run, a form
 * has no onSubmit and the browser submits it by itself. As a GET, that would
 * put every field in the URL: in the history, in server logs, in Referer.
 *
 * Two defences, tested apart: the submit button is disabled in the server's
 * HTML, and the form is method="post" for whatever submits it anyway.
 */
import type { Locator, Page } from "@playwright/test";

import { createReadyBusiness, uniquePhone } from "./support/api";
import { businessDay, longDay } from "./support/dates";
import { expect, openPage, test } from "./support/fixtures";

/** Records every address the page asks for. */
function recordUrls(page: Page): string[] {
  const urls: string[] = [];
  page.on("request", (request) => urls.push(request.url(), request.headers()["referer"] ?? ""));
  return urls;
}

/** No value in the address bar, in the tab's history or in any request's address. */
async function expectNotInAnyUrl(page: Page, requested: string[], values: string[]) {
  const devtools = await page.context().newCDPSession(page);
  const { entries } = await devtools.send("Page.getNavigationHistory");
  const urls = [page.url(), ...entries.map((entry) => entry.url), ...requested];
  for (const url of urls) {
    const readable = decodeURIComponent(url.replace(/\+/g, " "));
    for (const value of values) expect(readable).not.toContain(value);
  }
}

/** Submit as the browser does without React: no onSubmit, no disabled button in the way. */
async function submitNatively(page: Page, form: Locator, values: string[]) {
  const sent = page.waitForRequest((request) => request.isNavigationRequest());
  await form.evaluate((element) => HTMLFormElement.prototype.submit.call(element));
  const request = await sent;
  expect(request.method()).toBe("POST");
  const body = new URLSearchParams(request.postData() ?? "");
  expect([...body.values()]).toEqual(expect.arrayContaining(values)); // it really was submitted
  await page.waitForLoadState();
}

test("without JavaScript the login form puts nothing in the URL", async ({ openBrowser }) => {
  const page = await openBrowser({ javaScriptEnabled: false });
  const requested = recordUrls(page);
  const values = ["nojs@example.com", "a secret kept out of URLs"];
  await page.goto("/login");
  await page.getByLabel("Email").fill(values[0]!);
  await page.getByLabel("Password").fill(values[1]!);

  await expect(page.getByRole("button", { name: "Log in" })).toBeDisabled();
  await page.getByLabel("Password").press("Enter");
  await expect(page.getByLabel("Email")).toHaveValue(values[0]!); // Enter submitted nothing

  await submitNatively(page, page.locator("form"), values);
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await expectNotInAnyUrl(page, requested, values);
});

test("the other sign-in forms are safe in the server's HTML too", async ({ openBrowser }) => {
  const page = await openBrowser({ javaScriptEnabled: false });
  for (const url of ["/signup", "/forgot-password"]) {
    await page.goto(url);
    await expect(page.locator("form")).toHaveAttribute("method", "post");
    await expect(page.locator("form button[type=submit]")).toBeDisabled();
  }
  // The server cannot see the token in the fragment, so it sends no form at all.
  for (const url of ["/reset-password", "/accept-invite"]) {
    await page.goto(`${url}#token=anything`);
    await expect(page.locator("form")).toHaveCount(0);
  }
});

test("the booking form puts nothing in the URL", async ({ openBrowser }) => {
  const business = await createReadyBusiness("Native");
  const values = ["Nameless Customer", uniquePhone(), "customer@example.com", "a private note"];

  await test.step("without JavaScript the page offers no form to fill in", async () => {
    const page = await openBrowser({ javaScriptEnabled: false });
    await page.goto(`/book/${business.slug}`);
    await page.getByRole("button", { name: business.service.name }).click();
    await expect(page.locator("form, input, textarea")).toHaveCount(0);
    expect(new URL(page.url()).search).toBe("");
  });

  await test.step("the details form, submitted by the browser itself", async () => {
    const page = await openBrowser();
    const requested = recordUrls(page);
    await openPage(page, `/book/${business.slug}`);
    await page.getByRole("button", { name: business.service.name }).click();
    await page.getByRole("radio", { name: longDay(businessDay(3)), exact: true }).click();
    await page.getByRole("button", { name: "10:00 am", exact: true }).click();
    await page.getByLabel("Name").fill(values[0]!);
    await page.getByLabel("Phone").fill(values[1]!);
    await page.getByLabel("Email (optional)").fill(values[2]!);
    await page.getByLabel("Note for the business (optional)").fill(values[3]!);
    await submitNatively(page, page.locator("form"), values);
    await expect(page.getByRole("heading", { name: business.name })).toBeVisible();
    await expectNotInAnyUrl(page, requested, values);
  });
});
