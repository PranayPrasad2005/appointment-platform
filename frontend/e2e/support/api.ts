/**
 * The API, called from Node: sets up what a journey needs but does not test
 * (journey 1 does all of it through the screens), and checks what no screen shows.
 */
import { randomUUID } from "node:crypto";

import { expect } from "@playwright/test";

import type { components } from "../../src/lib/api/schema";
import { PRODUCT_NAME } from "../../src/lib/product";
import { businessDay, businessInstant, BUSINESS_ZONE } from "./dates";
import { API_URL } from "./env";
import { emailsTo, type Email } from "./stores";

type Schemas = components["schemas"];

export const PASSWORD = "a quiet loom at dawn";

/** Short and different every time, so no test ever meets another's data. */
export const unique = () => randomUUID().slice(0, 8);

/** An Indian mobile number as the API stores it. */
export const uniquePhone = () => `+9198${String(Math.floor(Math.random() * 1e8)).padStart(8, "0")}`;

export async function call<T>(method: string, path: string, options: { token?: string; body?: unknown; headers?: Record<string, string> } = {}): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
      ...options.headers,
    },
    ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
  });
  const text = await response.text();
  if (!response.ok) throw new Error(`${method} ${path}: ${response.status} ${text}`);
  return (text ? JSON.parse(text) : undefined) as T;
}

/** Wait for the worker to deliver the newest email with this subject. */
export async function waitForEmail(address: string, subject: string): Promise<Email> {
  let found: Email | undefined;
  await expect
    .poll(async () => (found = (await emailsTo(address)).filter((email) => email.subject === subject).at(-1)), {
      message: `email "${subject}" to ${address}`,
      timeout: 15_000,
    })
    .toBeTruthy();
  return found!;
}

/** The subject of every invitation. It never names the business, which its owner chose freely. */
export const INVITATION_SUBJECT = `You are invited to join a team on ${PRODUCT_NAME}`;

/** The link in an email, checked to carry its token in the fragment, not the query string. */
export function linkIn(email: Email, path: string, key = "token"): string {
  const link = /https?:\/\/\S+/.exec(email.text)?.[0] ?? "";
  const url = new URL(link);
  expect(url.pathname).toBe(path);
  expect(url.search).toBe("");
  expect(url.hash).toMatch(new RegExp(`^#${key}=.{20,}$`));
  return link;
}

export interface Business {
  email: string;
  password: string;
  token: string;
  userId: string;
  tenantId: string;
  slug: string;
  name: string;
}

export interface ReadyBusiness extends Business {
  service: Schemas["ServiceOut"];
  staff: Schemas["StaffOut"];
}

/** A verified owner with an empty business. */
export async function createBusiness(label: string): Promise<Business> {
  const id = unique();
  const email = `${label.toLowerCase()}-${id}@example.com`;
  const name = `${label} Studio ${id}`;
  await call("POST", "/auth/signup", { body: { email, password: PASSWORD, business_name: name } });
  const link = linkIn(await waitForEmail(email, "Confirm your email address"), "/verify-email");
  await call("POST", "/auth/verify-email", { body: { token: link.split("#token=")[1] } });
  const session = await call<Schemas["SessionOut"]>("POST", "/auth/login", { body: { email, password: PASSWORD } });
  const token = session.access_token;
  const me = await call<Schemas["MeOut"]>("GET", "/auth/me", { token });
  return { email, password: PASSWORD, token, userId: me.user_id, tenantId: me.tenant.id, slug: me.tenant.slug, name };
}

/** ...set up in India with one service and one person, 09:00-17:00 every day, so no test depends on the weekday. */
export async function createReadyBusiness(label: string): Promise<ReadyBusiness> {
  const business = await createBusiness(label);
  const { token } = business;
  const id = unique();
  await call("PATCH", "/booking-settings", { token, body: { country_code: "IN", timezone: BUSINESS_ZONE } });
  const service = await call<Schemas["ServiceOut"]>("POST", "/services", {
    token,
    body: { name: `${label} Haircut ${id}`, duration_minutes: 45, buffer_minutes: 0, price_minor: 49950 },
  });
  return { ...business, service, staff: await createStaff(token, service.id, `${label} Stylist ${id}`) };
}

/** Someone who offers this service, 09:00-17:00 every day. */
export async function createStaff(token: string, serviceId: string, name: string): Promise<Schemas["StaffOut"]> {
  const person = await call<Schemas["StaffOut"]>("POST", "/staff", { token, body: { name } });
  const staff = await call<Schemas["StaffOut"]>("PUT", `/staff/${person.id}/services`, { token, body: { service_ids: [serviceId] } });
  await call("PUT", `/staff/${person.id}/hours`, {
    token,
    body: { intervals: [1, 2, 3, 4, 5, 6, 7].map((weekday) => ({ weekday, start_time: "09:00", end_time: "17:00" })) },
  });
  return staff;
}

/** A booking three days ahead at 11:00, by a customer whose name says whose they are. */
export async function createBooking(business: ReadyBusiness, label: string, staffId?: string): Promise<Schemas["BookingOut"]> {
  return call<Schemas["BookingOut"]>("POST", "/bookings", {
    token: business.token,
    headers: { "Idempotency-Key": randomUUID() },
    body: {
      service_id: business.service.id,
      ...(staffId ? { staff_id: staffId } : {}),
      start_at: businessInstant(businessDay(3), "11:00").toISOString(),
      customer: { name: `${label} Customer ${unique()}`, phone: uniquePhone() },
    },
  });
}

export async function listBookings(business: Business): Promise<Schemas["BookingOut"][]> {
  const range = new URLSearchParams({ from: businessDay(0), to: businessDay(30) });
  return (await call<{ items: Schemas["BookingOut"][] }>("GET", `/bookings?${range}`, { token: business.token })).items;
}
