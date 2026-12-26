/**
 * Automatic emails from the dashboard: switch review requests on, preview one,
 * then mark a visit and correct the mark. (n8n, which would ask for the emails, comes in 4b-2;
 * the timing rules are tested in the backend.)
 */
import { call, createBooking, createReadyBusiness } from "./support/api";
import { expect, expectAccessible, expectToday, goTo, logIn, test } from "./support/fixtures";
import { makeBookingPast } from "./support/stores";

test("owner turns on review requests, previews one, and corrects a visit's outcome", async ({ openBrowser, watch }) => {
  watch.expectFailure("POST", "/auth/refresh", 401); // no session yet: the login page
  const business = await createReadyBusiness("Automatic");
  const booking = await createBooking(business, "Automatic");
  makeBookingPast(booking.id);
  const page = await openBrowser();
  await logIn(page, business);
  await expectToday(page);

  await test.step("review requests need a link; the preview names the website", async () => {
    await goTo(page, "Settings");
    await page.getByRole("switch", { name: "Ask for a review" }).click();
    await page.getByRole("button", { name: "Save settings" }).click();
    await expect(page.getByText("Add your review link, or switch review requests off.")).toBeVisible();
    await page.getByLabel("Review link").fill("https://g.page/r/automatic/review");
    await page.getByRole("button", { name: "Preview: Ask for a review" }).click();
    const preview = page.getByRole("dialog", { name: "Preview: Review request" });
    await expect(preview.getByText("g.page", { exact: true })).toBeVisible();
    await expect(preview.getByText("https://g.page/r/automatic/review")).toBeVisible();
    await expectAccessible(page, "settings: email preview");
    await preview.getByRole("button", { name: "Close" }).click();
    await page.getByRole("button", { name: "Save settings" }).click();
    await expect(page.getByText("Settings saved", { exact: true }).first()).toBeVisible();
    await expectAccessible(page, "settings: automatic emails");
    await page.reload(); // from the server
    await expect(page.getByRole("switch", { name: "Ask for a review" })).toBeChecked();
  });

  await test.step("mark completed, then correct it to a no-show", async () => {
    await page.goto(`/dashboard/bookings?booking=${booking.id}`);
    const drawer = page.getByRole("dialog", { name: booking.customer_name });
    await drawer.getByRole("button", { name: /^Completed/ }).click();
    await page.getByRole("button", { name: "Mark completed" }).click();
    await drawer.getByRole("button", { name: /^Change to no-show/ }).click();
    await page.getByRole("button", { name: "Mark no-show" }).click();
    await expect(drawer.getByRole("button", { name: /^Change to completed/ })).toBeVisible();
  });
  const saved = await call<{ status: string; follow_up_sent: boolean }>("GET", `/bookings/${booking.id}`, { token: business.token });
  expect(saved).toMatchObject({ status: "no_show", follow_up_sent: false });
});
