/** Journey 4: a password reset ends every session, and only the new password works afterwards. */
import { createReadyBusiness, linkIn, waitForEmail } from "./support/api";
import { expect, expectToday, logIn, openPage, test } from "./support/fixtures";

test("resetting the password logs out the old session", async ({ openBrowser, watch }) => {
  const business = await createReadyBusiness("Reset");
  const newPassword = "an entirely different thread";

  watch.expectFailure("POST", "/auth/refresh", 401); // both browsers start signed out; later, the ended session
  const old = await openBrowser();
  await logIn(old, business);
  await expectToday(old);

  const other = await openBrowser();
  await test.step("reset in another browser, through the email", async () => {
    await openPage(other, "/login");
    await other.getByRole("link", { name: "Forgot your password?" }).click();
    await expect(other.getByRole("heading", { name: "Forgot your password?" })).toBeVisible();
    await other.getByLabel("Email").fill(business.email);
    await other.getByRole("button", { name: "Send the link" }).click();
    await expect(other.getByRole("heading", { name: "Check your email" })).toBeVisible();
  });
  const link = linkIn(await waitForEmail(business.email, "Reset your password"), "/reset-password");

  async function chooseNewPassword(password: string) {
    await openPage(other, link);
    await other.getByLabel("New password").fill(password);
    await other.getByLabel("Type it again").fill(password);
    await other.getByRole("button", { name: "Save new password" }).click();
  }
  await chooseNewPassword(newPassword);
  await expect(other.getByRole("heading", { name: "Password changed" })).toBeVisible();

  await test.step("the old session is over at its next request", async () => {
    // No reload: the page still holds an access token that has not expired.
    // The API must refuse it, and the refresh cookie too.
    watch.expectFailure("GET", "/customers", 401);
    await old.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Customers" }).click();
    await expect(old).toHaveURL(/\/login$/);
    await expect(old.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  });

  await test.step("the old password no longer works", async () => {
    watch.expectFailure("POST", "/auth/login", 401);
    await logIn(old, business);
    await expect(old.getByText("invalid email or password", { exact: false })).toBeVisible();
    await expect(old).toHaveURL(/\/login$/);
  });

  await test.step("the new one does", async () => {
    await logIn(old, { email: business.email, password: newPassword });
    await expectToday(old);
  });

  await test.step("the link works once", async () => {
    watch.expectFailure("POST", "/auth/reset-password", 400);
    await other.goto("/login"); // the same address with only a new # would not load the page again
    await chooseNewPassword("a third password, never set");
    await expect(other.getByRole("heading", { name: "This link does not work" })).toBeVisible();
  });
});
