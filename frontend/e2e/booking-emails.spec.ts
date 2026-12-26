/** A booking's emails: publisher, worker, templates and the manage link, end to end. */
import { devices } from "@playwright/test";

import { createReadyBusiness, linkIn, unique, uniquePhone, waitForEmail } from "./support/api";
import { businessDay, longDay } from "./support/dates";
import { expect, expectAccessible, openPage, test } from "./support/fixtures";
import { emailsTo } from "./support/stores";

test("a customer books, opens the link in the email, cancels, and both sides are told", async ({ openBrowser }) => {
  const business = await createReadyBusiness("Email");
  const day = businessDay(3);
  const customer = { name: `Meera ${unique()}`, phone: uniquePhone(), email: `meera-${unique()}@example.com` };
  const note = `private ${unique()}`;
  const page = await openBrowser(devices["Pixel 7"]!);

  await test.step("book online with an email address", async () => {
    await openPage(page, `/book/${business.slug}`);
    await page.getByRole("button", { name: business.service.name }).click();
    await page.getByRole("radio", { name: longDay(day), exact: true }).click();
    await page.getByRole("button", { name: "10:00 am", exact: true }).click();
    await page.getByLabel("Name").fill(customer.name);
    await page.getByLabel("Phone").fill(customer.phone);
    await page.getByLabel("Email (optional)").fill(customer.email);
    await page.getByLabel("Note for the business (optional)").fill(note);
    await page.getByRole("button", { name: "Continue" }).click();
    await page.getByRole("button", { name: "Confirm booking" }).click();
    await expect(page.getByRole("heading", { name: "You’re booked" })).toBeVisible();
    await expect(page.getByText("A confirmation email is on its way")).toBeVisible();
    await expect(page.getByText(customer.email)).toBeVisible();
    await expectAccessible(page, "booking page: confirmation with an email");
  });
  const shownLink = await page.getByLabel("Manage link").inputValue();

  const confirmation = await waitForEmail(customer.email, "Your booking is confirmed");
  expect(confirmation.text).toContain("10:00 am – 10:45 am, Kolkata time (GMT+5:30)");
  expect(confirmation.text).toContain(business.service.name);
  expect(confirmation.text).not.toContain(note);
  const link = linkIn(confirmation, `/book/${business.slug}/manage`, "t");
  expect(link).not.toBe(shownLink); // its own token

  const notice = await waitForEmail(business.email, "New online booking");
  expect(notice.text).toContain(customer.name);
  expect(notice.text).not.toContain(note);

  await test.step("cancel with the link from the email", async () => {
    await page.goto(link);
    await expect(page.getByRole("heading", { name: business.service.name })).toBeVisible();
    await page.getByRole("button", { name: "Cancel booking" }).click();
    await page.getByRole("dialog", { name: "Cancel this booking?" }).getByRole("button", { name: "Cancel booking" }).click();
    await expect(page.getByText("Your booking is cancelled")).toBeVisible();
  });

  expect((await waitForEmail(customer.email, "Your booking is cancelled")).text).toContain("as you asked");
  expect((await waitForEmail(business.email, "A booking was cancelled")).text).toContain("The customer cancelled");
  expect((await emailsTo(customer.email)).map((email) => email.subject)).toEqual([
    "Your booking is confirmed",
    "Your booking is cancelled",
  ]);
});
