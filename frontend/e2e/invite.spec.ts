/** Journey 7: an owner invites a colleague, who joins, sees only their own work, is later removed, and starts a business of their own. */
import type { components } from "../src/lib/api/schema";
import { call, createBooking, createReadyBusiness, createStaff, INVITATION_SUBJECT, linkIn, PASSWORD, unique, waitForEmail } from "./support/api";
import { expect, expectAccessible, expectToday, goTo, logIn, test } from "./support/fixtures";

test("an invited staff member joins, sees only their own bookings, loses access when removed, and creates their own business", async ({ openBrowser, watch }) => {
  const business = await createReadyBusiness("Invite");
  const other = await createStaff(business.token, business.service.id, `Invite Other ${unique()}`);
  const theirs = await createBooking(business, "Theirs", business.staff.id);
  const others = await createBooking(business, "Others", other.id);
  const email = `colleague-${unique()}@example.com`;

  watch.expectFailure("POST", "/auth/refresh", 401); // both people arrive signed out; later, the removed session
  const owner = await openBrowser();
  const members = owner.getByRole("list", { name: "Members" });
  const invitations = owner.getByRole("list", { name: "Invitations" });

  await test.step("the owner invites a colleague for a team member", async () => {
    await logIn(owner, business);
    await expectToday(owner);
    await goTo(owner, "Team");
    await owner.getByRole("button", { name: "Invite someone" }).click();
    await owner.getByLabel("Email").fill(email);
    await owner.getByRole("combobox", { name: "Team member" }).click();
    await owner.getByRole("option", { name: business.staff.name }).click();
    await expectAccessible(owner, "invite dialog");
    await owner.getByRole("button", { name: "Send invitation" }).click();
    await expect(invitations.getByText(email)).toBeVisible();
    await expect(invitations.getByText("Pending")).toBeVisible();
    await expectAccessible(owner, "team page with members");
  });

  const link = linkIn(await waitForEmail(email, INVITATION_SUBJECT), "/accept-invite");
  const colleague = await openBrowser();

  await test.step("the colleague chooses a password through the emailed link", async () => {
    const response = colleague.waitForResponse((r) => new URL(r.url()).pathname === "/accept-invite");
    await colleague.goto(link);
    expect((await response).headers()["referrer-policy"]).toBe("no-referrer");
    await expect(colleague.getByRole("heading", { name: `Join ${business.name}` })).toBeVisible();
    expect(colleague.url()).not.toContain("token");
    await expect(colleague.getByLabel("Email")).toHaveValue(email);
    await expectAccessible(colleague, "accept invitation");
    await colleague.getByLabel("New password").fill(PASSWORD);
    await colleague.getByLabel("Type it again").fill(PASSWORD);
    await colleague.getByRole("button", { name: "Create account and join" }).click();
    await expect(colleague.getByRole("heading", { name: "You have joined the team" })).toBeVisible();
  });

  await test.step("they see their own bookings only", async () => {
    await colleague.getByRole("link", { name: "Log in" }).click();
    await logIn(colleague, { email, password: PASSWORD });
    await expectToday(colleague);
    await goTo(colleague, "Bookings");
    await expect(colleague.getByRole("row", { name: theirs.customer_name })).toBeVisible();
    await expect(colleague.getByRole("row")).toHaveCount(2); // the heading and their one booking
    await expect(colleague.locator("body")).not.toContainText(others.customer_name);
  });

  await test.step("and no owner actions", async () => {
    await goTo(colleague, "Team");
    await expect(colleague.getByRole("heading", { name: "Your access" })).toBeVisible();
    for (const name of ["Add a team member", "Invite someone", "Change role", "Remove"]) {
      await expect(colleague.getByRole("button", { name })).toHaveCount(0);
    }
    // The buttons are only a courtesy: the API refuses too.
    const session = await call<components["schemas"]["SessionOut"]>("POST", "/auth/login", { body: { email, password: PASSWORD } });
    const token = session.access_token;
    await expect(call("GET", "/members", { token })).rejects.toThrow(/403/);
    await expect(call("POST", "/invitations", { token, body: { email: `x-${email}`, role: "staff" } })).rejects.toThrow(/403/);
    await expect(call("PATCH", "/booking-settings", { token, body: { timezone: "UTC" } })).rejects.toThrow(/403/);
    await goTo(colleague, "Bookings"); // where they are when the owner removes them
    await expect(colleague.getByRole("row", { name: theirs.customer_name })).toBeVisible();
  });

  await test.step("the owner removes them", async () => {
    await owner.reload();
    await expect(members.getByText(email)).toBeVisible();
    await expect(invitations).toHaveCount(0); // accepted
    await owner.getByRole("button", { name: `Remove ${email}` }).click();
    await owner.getByRole("dialog").getByRole("button", { name: "Remove", exact: true }).click();
    await expect(members.getByText(email)).toHaveCount(0);
  });

  await test.step("their next request ends on the login page", async () => {
    // No reload: the page still holds an access token that has not expired.
    // A new filter is exactly one request; opening a screen can be several, or none if cached.
    watch.expectFailure("GET", "/bookings", 401);
    await colleague.getByRole("combobox", { name: "Status" }).click();
    await colleague.getByRole("option", { name: "Cancelled" }).click();
    await expect(colleague).toHaveURL(/\/login$/);
    await expect(colleague.locator("body")).not.toContainText(theirs.customer_name);
  });

  const own = `Colleague Studio ${unique()}`;

  await test.step("logging in, they are offered a business of their own", async () => {
    await logIn(colleague, { email, password: PASSWORD });
    await expect(colleague).toHaveURL(/\/create-business$/);
    await expect(colleague.getByText(/You do not belong to a business/)).toBeVisible();
    await expect(colleague.getByText(/invite you again/)).toBeVisible();
    await expectAccessible(colleague, "create business");
  });

  await test.step("they create it and are its owner, starting from an empty business", async () => {
    await colleague.getByLabel("Business name").fill(own);
    await colleague.getByRole("button", { name: "Create business" }).click();
    await expectToday(colleague);
    const sidebar = colleague.getByRole("complementary");
    await expect(sidebar.getByText(own)).toBeVisible();
    await expect(sidebar.getByText("Owner", { exact: true })).toBeVisible();
    const setup = colleague.getByRole("region", { name: "Get ready for bookings" });
    await expect(setup.getByRole("listitem").first()).toContainText("Check your timezone and country");
    await goTo(colleague, "Team");
    await expect(colleague.getByRole("list", { name: "Members" }).getByText(email)).toBeVisible();
    await expect(colleague.locator("body")).not.toContainText(business.staff.name);
  });

  await test.step("the server agrees: one business, theirs, and not the old one", async () => {
    const session = await call<components["schemas"]["SessionOut"]>("POST", "/auth/login", { body: { email, password: PASSWORD } });
    expect(session.status).toBe("authenticated"); // no choice to make: they belong to one business only
    const me = await call<components["schemas"]["MeOut"]>("GET", "/auth/me", { token: session.access_token });
    expect(me.tenant).toMatchObject({ name: own, role: "owner" });
    expect(me.tenant.id).not.toBe(business.tenantId);
  });
});
