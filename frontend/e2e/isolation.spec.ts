/** Journeys 5 and 6: one business's data never shows in another's session. */
import type { Page } from "@playwright/test";

import { call, createBooking, createReadyBusiness, INVITATION_SUBJECT, linkIn, waitForEmail } from "./support/api";
import { businessDay } from "./support/dates";
import { API_URL } from "./support/env";
import { expect, expectToday, goTo, logIn, openPage, test } from "./support/fixtures";

/** Collects every API response body the page receives from now on: data can leak without being shown. */
function recordApiBodies(page: Page) {
  const bodies: Promise<string>[] = [];
  page.on("response", (response) => {
    // A preflight has no body; one cut off by a navigation never reached the page.
    if (response.url().startsWith(API_URL) && response.request().method() !== "OPTIONS") bodies.push(response.text().catch(() => ""));
  });
  return async () => (await Promise.all(bodies)).join("\n");
}

test("business B cannot see business A's bookings, customers or team", async ({ openBrowser, watch }) => {
  const a = await createReadyBusiness("Alpha");
  const b = await createReadyBusiness("Beta");
  const bookingA = await createBooking(a, "Alpha");
  const bookingB = await createBooking(b, "Beta");
  const secrets = [bookingA.customer_name, bookingA.customer_phone, a.service.name, a.staff.name, a.name];

  const urls = {
    booking: `/dashboard/bookings?booking=${bookingA.id}`,
    calendar: `/dashboard/calendar?view=day&date=${businessDay(3)}&booking=${bookingA.id}`,
    customer: `/dashboard/customers?customer=${bookingA.customer_id}`,
    staff: `/dashboard/team/${a.staff.id}`,
  };
  watch.expectFailure("POST", "/auth/refresh", 401); // both owners arrive signed out

  await test.step("A's own links work for A", async () => {
    // Without this, "B sees nothing" could just mean that the links are wrong.
    const page = await openBrowser();
    await logIn(page, a);
    await expectToday(page);
    for (const url of [urls.booking, urls.calendar, urls.customer]) {
      await page.goto(url);
      await expect(page.getByRole("dialog", { name: bookingA.customer_name })).toBeVisible();
    }
    await page.goto(urls.staff);
    await expect(page.getByRole("heading", { level: 1, name: a.staff.name })).toBeVisible();
  });

  const page = await openBrowser();
  const received = recordApiBodies(page);
  await logIn(page, b);
  await expectToday(page);

  await test.step("B's lists hold B's data only", async () => {
    await goTo(page, "Bookings");
    await expect(page.getByRole("row", { name: bookingB.customer_name })).toBeVisible();
    await expect(page.getByRole("row")).toHaveCount(2); // the heading and B's one booking
    await goTo(page, "Customers");
    await expect(page.getByRole("row", { name: bookingB.customer_name })).toBeVisible();
    await expect(page.getByRole("row")).toHaveCount(2);
  });

  await test.step("A's links say not found to B", async () => {
    watch.expectFailure("GET", `/bookings/${bookingA.id}`, 404);
    watch.expectFailure("GET", `/customers/${bookingA.customer_id}`, 404);
    watch.expectFailure("GET", `/staff/${a.staff.id}`, 404);
    const visits: [string, string][] = [
      [urls.booking, "This booking is not available."],
      [urls.calendar, "This booking is not available."],
      [urls.customer, "This customer was not found."],
      [urls.staff, "This team member does not exist"],
    ];
    for (const [url, message] of visits) {
      await page.goto(url);
      await expect(page.getByText(message)).toBeVisible();
      for (const secret of secrets) await expect(page.locator("body")).not.toContainText(secret);
    }
  });

  const bodies = await received();
  expect(bodies).toContain(bookingB.customer_name); // the recording works
  for (const secret of secrets) expect(bodies).not.toContain(secret);
});

test("switching business leaves nothing of the first one behind", async ({ openBrowser, watch }) => {
  const first = await createReadyBusiness("First");
  const second = await createReadyBusiness("Second");
  await call("POST", "/invitations", { token: second.token, body: { email: first.email, role: "manager" } });
  const invitation = linkIn(await waitForEmail(first.email, INVITATION_SUBJECT), "/accept-invite");
  const inFirst = await createBooking(first, "First");
  const inSecond = await createBooking(second, "Second");
  // Not the business's name: the user belongs to both, and the menu lists them.
  const secrets = [inFirst.customer_name, inFirst.customer_phone, first.service.name, first.staff.name];

  watch.expectFailure("POST", "/auth/refresh", 401); // arrives signed out
  const page = await openBrowser();
  const menu = page.getByRole("button", { name: /Account and businesses/ });
  const expectNothingOfFirst = async () => {
    for (const secret of secrets) await expect(page.locator("body")).not.toContainText(secret);
  };

  await test.step("accept the second business's invitation while logged in to the first", async () => {
    await logIn(page, first);
    await expectToday(page);
    await openPage(page, invitation);
    await page.getByRole("button", { name: "Accept invitation" }).click();
    await expectToday(page);
    await expect(page.getByRole("complementary").getByText(second.name)).toBeVisible(); // straight into the new one
    await menu.click();
    await page.getByRole("menuitem", { name: "Log out" }).click();
    await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  });

  await test.step("choose the first business at login, and fill the cache", async () => {
    await logIn(page, first);
    await expect(page.getByRole("heading", { name: "Which business?" })).toBeVisible();
    await page.getByRole("button", { name: first.name }).click();
    await expectToday(page);
    for (const screen of ["Services", "Team"]) await goTo(page, screen);
    await goTo(page, "Bookings");
    await expect(page.getByRole("row", { name: inFirst.customer_name })).toBeVisible();
    await goTo(page, "Customers");
    await page.getByRole("button", { name: inFirst.customer_name }).click();
    await expect(page.getByRole("dialog", { name: inFirst.customer_name })).toContainText(inFirst.customer_phone);
    await page.getByRole("button", { name: "Close" }).click();
  });

  const received = recordApiBodies(page);
  await test.step("switch", async () => {
    await menu.click();
    await page.getByRole("menuitem", { name: second.name }).click();
    await expect(page.getByRole("complementary").getByText(second.name)).toBeVisible();
    await expectToday(page);
    await expectNothingOfFirst();
  });

  await test.step("every screen shows the second business", async () => {
    await goTo(page, "Bookings");
    await expect(page.getByRole("row", { name: inSecond.customer_name })).toBeVisible();
    await expect(page.getByRole("row")).toHaveCount(2);
    await expectNothingOfFirst();
    await goTo(page, "Customers");
    await expect(page.getByRole("row", { name: inSecond.customer_name })).toBeVisible();
    await expect(page.getByRole("row")).toHaveCount(2);
    await expectNothingOfFirst();
    await goTo(page, "Services");
    await expect(page.getByRole("row", { name: second.service.name })).toBeVisible();
    await expectNothingOfFirst();
    await goTo(page, "Team");
    await expect(page.getByText(second.staff.name)).toBeVisible();
    await expectNothingOfFirst();
  });

  await test.step("a reload stays in the second business", async () => {
    await page.reload();
    await expect(page.getByText(second.staff.name)).toBeVisible();
    await expectNothingOfFirst();
  });

  await test.step("an old link of the first business finds nothing", async () => {
    watch.expectFailure("GET", `/customers/${inFirst.customer_id}`, 404);
    await page.goto(`/dashboard/customers?customer=${inFirst.customer_id}`);
    await expect(page.getByText("This customer was not found.")).toBeVisible();
    await expectNothingOfFirst();
  });

  const bodies = await received();
  expect(bodies).toContain(inSecond.customer_name);
  for (const secret of secrets) expect(bodies).not.toContain(secret);
});
