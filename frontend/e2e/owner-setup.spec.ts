/** Journey 1: a new owner gets from nothing to a business customers can book, using only the screens. */
import { businessDay, longDay } from "./support/dates";
import { linkIn, PASSWORD, unique, waitForEmail } from "./support/api";
import { expect, expectAccessible, expectToday, logIn, test } from "./support/fixtures";

test("owner signs up, verifies, and sets the business up", async ({ openBrowser, watch }) => {
  watch.expectFailure("POST", "/auth/refresh", 401); // no session yet: signup, verify and login pages
  const page = await openBrowser();
  const id = unique();
  const owner = { email: `setup-${id}@example.com`, password: PASSWORD };
  const business = `Setup Studio ${id}`;
  const service = `Setup Haircut ${id}`;
  const stylist = `Asha ${id}`;
  const toast = (text: string) => page.getByText(text, { exact: true }).first();

  await test.step("sign up", async () => {
    await page.goto("/signup");
    await page.getByLabel("Business name").fill(business);
    await page.getByLabel("Email").fill(owner.email);
    await page.getByLabel("Password").fill(owner.password);
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
  });

  await test.step("verify through the emailed link", async () => {
    const email = await waitForEmail(owner.email, "Confirm your email address");
    expect(email.text).toContain(business);
    await page.goto(linkIn(email, "/verify-email"));
    await expect(page.getByRole("heading", { name: "Email confirmed" })).toBeVisible();
    expect(new URL(page.url()).hash).toBe(""); // the single-use token does not stay in the address
  });

  await test.step("log in", async () => {
    await page.goto("/login");
    await expect(page.getByRole("button", { name: "Log in" })).toBeVisible();
    await expectAccessible(page, "login");
    await logIn(page, owner);
    await expectToday(page);
    await expect(page.getByRole("heading", { name: "Get ready for bookings" })).toBeVisible();
    await expect(page.getByText("Confirm your email address")).toHaveCount(0); // verified, so nothing to confirm
    await expectAccessible(page, "dashboard, before setup");
  });

  const nav = page.getByRole("navigation", { name: "Main" });

  await test.step("settings", async () => {
    await nav.getByRole("link", { name: "Settings" }).click();
    await page.getByRole("combobox", { name: "Country" }).fill("indi");
    await page.getByRole("option", { name: /^India / }).click();
    await page.getByRole("button", { name: "Use Asia/Kolkata" }).click();
    await page.getByRole("button", { name: "Save settings" }).click();
    await page.getByRole("button", { name: "Change timezone" }).click();
    await expect(toast("Settings saved")).toBeVisible();
  });

  await test.step("service", async () => {
    await nav.getByRole("link", { name: "Services" }).click();
    await page.getByRole("button", { name: "Add your first service" }).click();
    const dialog = page.getByRole("dialog", { name: "Add a service" });
    await dialog.getByLabel("Name").fill(service);
    await dialog.getByLabel("Price").fill("499.50");
    await dialog.getByRole("spinbutton", { name: "Duration" }).fill("45");
    await dialog.getByRole("button", { name: "Add service" }).click();
    const row = page.getByRole("row", { name: service });
    await expect(row).toContainText("45 min");
    await expect(row).toContainText("₹499.50");
  });

  await test.step("staff with a service and weekly hours", async () => {
    await nav.getByRole("link", { name: "Team" }).click();
    await page.getByRole("button", { name: "Add the first person" }).click();
    const dialog = page.getByRole("dialog", { name: "Add a team member" });
    await dialog.getByLabel("Name").fill(stylist);
    await dialog.getByRole("button", { name: /^Add/ }).click();
    await expect(page.getByRole("heading", { level: 1, name: stylist })).toBeVisible();

    await page.getByRole("checkbox", { name: service }).click();
    await page.getByRole("button", { name: "Save services" }).click();
    await expect(toast("Services saved")).toBeVisible();

    for (const day of ["Monday", "Saturday", "Sunday"]) {
      await page.getByRole("button", { name: `Add hours on ${day}` }).click();
      await page.getByLabel(`${day}, interval 1, From`).fill("09:00");
      await page.getByLabel(`${day}, interval 1, To`).fill("17:00");
    }
    await page.getByRole("button", { name: "Copy Monday to Tue–Fri" }).click();
    await page.getByRole("button", { name: "Save hours" }).click();
    await expect(toast("Working hours saved")).toBeVisible();

    await page.reload(); // from the server, not from the form
    await expect(page.getByLabel("Friday, interval 1, From")).toHaveValue("09:00");
    await expect(page.getByLabel("Sunday, interval 1, To")).toHaveValue("17:00");
  });

  await test.step("the booking page offers it", async () => {
    await nav.getByRole("link", { name: "Settings" }).click();
    const link = await page.getByRole("textbox", { name: "Your booking link" }).inputValue();
    expect(link).toContain("/book/setup-studio-");
    await page.goto(link);
    await expect(page.getByRole("heading", { name: business })).toBeVisible();
    await page.getByRole("button", { name: service }).click();
    await page.getByRole("radio", { name: longDay(businessDay(3)), exact: true }).click();
    await expect(page.getByRole("button", { name: "9:00 am", exact: true })).toBeVisible();
  });
});
