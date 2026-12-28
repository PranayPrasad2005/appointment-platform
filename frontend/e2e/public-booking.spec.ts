/** Journeys 2 and 3: customers book without an account. */
import { devices, type Page } from "@playwright/test";

import { createReadyBusiness, listBookings, unique, uniquePhone, type ReadyBusiness } from "./support/api";
import { BUSINESS_ZONE, businessDay, businessInstant, clockIn, longDay } from "./support/dates";
import { API_URL } from "./support/env";
import { expect, expectAccessible, expectToday, goTo, logIn, openPage, test } from "./support/fixtures";

const PHONE = devices["Pixel 7"]!;

/** From the booking page's first step to "Choose a date and time" with the day chosen. */
async function chooseDay(page: Page, business: ReadyBusiness, day: string) {
  await openPage(page, `/book/${business.slug}`);
  await page.getByRole("button", { name: business.service.name }).click();
  await page.getByRole("radio", { name: longDay(day), exact: true }).click();
}

const slot = (page: Page, time: string) => page.getByRole("button", { name: time, exact: true });

const isBookingPost = (business: ReadyBusiness) => (r: { url(): string; request(): { method(): string } }) =>
  r.url() === `${API_URL}/public/${business.slug}/bookings` && r.request().method() === "POST";

test("a customer abroad books on a phone and cancels with the manage link", async ({ openBrowser, watch }) => {
  const business = await createReadyBusiness("Public");
  const day = businessDay(3);
  const start = businessInstant(day, "10:00");
  const customer = { name: `Meera ${unique()}`, phone: uniquePhone() };

  // The customer's phone is on Los Angeles time; the business and its owner are in India.
  const zone = "America/Los_Angeles";
  const phone = await openBrowser({ ...PHONE, timezoneId: zone });
  const deviceTime = clockIn(zone, start);
  const businessTime = "10:00 am – 10:45 am";

  /** The appointment shows on the business's clock, with its name, and nowhere on the device's. */
  async function expectBusinessTime(page: Page) {
    await expect(page.getByText(businessTime)).toBeVisible();
    await expect(page.getByText("Kolkata time (GMT+5:30)").first()).toBeVisible();
    await expect(page.locator("body")).not.toContainText(deviceTime);
  }

  await test.step("choose a service, a day and a time", async () => {
    await openPage(phone, `/book/${business.slug}`);
    expect(await phone.evaluate(() => Intl.DateTimeFormat().resolvedOptions().timeZone)).toBe(zone);
    expect(deviceTime).not.toBe("10:00 am");
    await expect(phone.getByRole("heading", { name: business.name })).toBeVisible();
    await expectAccessible(phone, "booking page: service");
    await chooseDay(phone, business, day);
    await expect(slot(phone, "9:00 am")).toBeVisible(); // opening time, in India
    await expect(slot(phone, "8:00 am")).toHaveCount(0);
    await expectAccessible(phone, "booking page: time");
    await slot(phone, "10:00 am").click();
  });

  await test.step("details, review, confirm", async () => {
    await expect(phone.getByRole("heading", { name: "Your details" })).toBeVisible();
    await expectAccessible(phone, "booking page: details");
    await phone.getByLabel("Name").fill(customer.name);
    await phone.getByLabel("Phone").fill(customer.phone);
    await phone.getByRole("button", { name: "Continue" }).click();
    await expect(phone.getByRole("heading", { name: "Check and confirm" })).toBeVisible();
    await expectBusinessTime(phone);
    await expectAccessible(phone, "booking page: review");
    const response = phone.waitForResponse(isBookingPost(business));
    await phone.getByRole("button", { name: "Confirm booking" }).click();
    const booked = (await (await response).json()) as { start_at: string };
    expect(new Date(booked.start_at)).toEqual(start); // the right moment, not only the right label
    await expect(phone.getByRole("heading", { name: "You’re booked" })).toBeVisible();
    await expectBusinessTime(phone);
    await expectAccessible(phone, "booking page: confirmation");
  });
  const manageLink = await phone.getByLabel("Manage link").inputValue();
  expect(manageLink).toMatch(new RegExp(`/book/${business.slug}/manage#t=.{20,}$`));

  watch.expectFailure("POST", "/auth/refresh", 401); // the owner arrives signed out
  const owner = await openBrowser({ timezoneId: BUSINESS_ZONE });
  const row = owner.getByRole("row", { name: customer.name });

  await test.step("the owner sees the booking", async () => {
    await logIn(owner, business);
    await expectToday(owner);
    await expectAccessible(owner, "dashboard");
    await goTo(owner, "Bookings");
    await expect(row).toContainText("Booked");
    await expect(row).toContainText(businessTime);
    await expect(row).toContainText(business.staff.name);
    await expectAccessible(owner, "dashboard: bookings");
  });

  await test.step("the customer cancels with the manage link", async () => {
    await phone.goto(manageLink);
    await expect(phone.getByRole("heading", { name: business.service.name })).toBeVisible();
    await expectBusinessTime(phone);
    await expectAccessible(phone, "manage page");
    await phone.getByRole("button", { name: "Cancel booking" }).click();
    const dialog = phone.getByRole("dialog", { name: "Cancel this booking?" });
    await dialog.getByLabel("Reason (optional)").fill("Travelling that week");
    await expectAccessible(phone, "manage page: cancel dialog");
    await dialog.getByRole("button", { name: "Cancel booking" }).click();
    await expect(phone.getByText("Your booking is cancelled")).toBeVisible();
    await expectAccessible(phone, "manage page: cancelled");
  });

  await test.step("the link is used up", async () => {
    watch.expectFailure("POST", `/public/${business.slug}/bookings/manage`, 400);
    await phone.reload();
    await expect(phone.getByText("This link no longer works")).toBeVisible();
  });

  await test.step("the owner sees it cancelled, and by whom", async () => {
    await owner.reload();
    await expect(row).toContainText("Cancelled");
    await row.getByRole("button").click();
    const drawer = owner.getByRole("dialog", { name: customer.name });
    await expect(drawer).toContainText("by the customer");
    await expect(drawer).toContainText("Travelling that week");
  });
});

test("a phone without crypto.randomUUID (plain http on the Wi-Fi) can book", async ({ openBrowser }) => {
  const business = await createReadyBusiness("Insecure");
  const customer = { name: `Asha ${unique()}`, phone: uniquePhone() };
  const phone = await openBrowser(PHONE);
  // The tests run on localhost, where browsers offer it. Take it away before any script runs.
  await phone.addInitScript(() => Reflect.deleteProperty(Crypto.prototype, "randomUUID"));

  await chooseDay(phone, business, businessDay(3));
  expect(await phone.evaluate(() => typeof crypto.randomUUID)).toBe("undefined");
  await slot(phone, "10:00 am").click();
  await phone.getByLabel("Name").fill(customer.name);
  await phone.getByLabel("Phone").fill(customer.phone);
  await phone.getByRole("button", { name: "Continue" }).click();
  const response = phone.waitForResponse(isBookingPost(business));
  await phone.getByRole("button", { name: "Confirm booking" }).click();
  expect((await response).status()).toBe(201);
  expect(await (await response).request().headerValue("Idempotency-Key")).toMatch(
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
  );
  await expect(phone.getByRole("heading", { name: "You’re booked" })).toBeVisible();
  expect((await listBookings(business)).map((b) => b.customer_name)).toEqual([customer.name]);
});

test("two customers confirm the same slot: one gets it, the other keeps their details", async ({ openBrowser, watch }) => {
  const business = await createReadyBusiness("Race"); // one person, so one booking per slot
  const day = businessDay(3);
  const customers = await Promise.all(
    ["First", "Second"].map(async (label) => ({ name: `${label} ${unique()}`, phone: uniquePhone(), page: await openBrowser(PHONE) })),
  );

  for (const { page, name, phone } of customers) {
    await chooseDay(page, business, day);
    await slot(page, "10:00 am").click();
    await page.getByLabel("Name").fill(name);
    await page.getByLabel("Phone").fill(phone);
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page.getByRole("button", { name: "Confirm booking" })).toBeVisible();
  }

  // Hold each request in the browser until both have been sent, so that they
  // really reach the API together and the database has to decide.
  let sent = 0;
  let release = () => {};
  const bothSent = new Promise<void>((resolve) => (release = resolve));
  for (const { page } of customers) {
    await page.route(`${API_URL}/public/${business.slug}/bookings`, async (route) => {
      if (++sent === 2) release();
      await bothSent;
      await route.continue();
    });
  }

  watch.expectFailure("POST", `/public/${business.slug}/bookings`, 409); // the loser's
  const statuses = await Promise.all(
    customers.map(async ({ page }) => {
      const response = page.waitForResponse(isBookingPost(business));
      await page.getByRole("button", { name: "Confirm booking" }).click();
      return (await response).status();
    }),
  );
  expect([...statuses].sort()).toEqual([201, 409]);
  const winner = customers[statuses.indexOf(201)]!;
  const loser = customers[statuses.indexOf(409)]!;

  await expect(winner.page.getByRole("heading", { name: "You’re booked" })).toBeVisible();
  const stored = await listBookings(business);
  expect(stored.map((b) => b.customer_name)).toEqual([winner.name]);

  await test.step("the loser picks another time without typing anything again", async () => {
    const { page, name, phone } = loser;
    await expect(page.getByText("Someone else just booked that time. Please pick another; your details are kept.")).toBeVisible();
    await expect(page.getByRole("radio", { name: longDay(day), exact: true })).toBeChecked(); // still the chosen day
    await expect(slot(page, "11:00 am")).toBeVisible();
    await expect(slot(page, "10:00 am")).toHaveCount(0);
    await slot(page, "11:00 am").click();
    await expect(page.getByLabel("Name")).toHaveValue(name);
    await expect(page.getByLabel("Phone")).toHaveValue(phone);
    await page.getByRole("button", { name: "Continue" }).click();
    await page.getByRole("button", { name: "Confirm booking" }).click();
    await expect(page.getByRole("heading", { name: "You’re booked" })).toBeVisible();
  });
  expect((await listBookings(business)).map((b) => b.customer_name)).toEqual([winner.name, loser.name]);
});
