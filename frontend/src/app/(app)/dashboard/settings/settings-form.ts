/**
 * The settings form's values, checks and conversions. Kept apart from the
 * screen so the rules (hours and days in, minutes out; the two combination
 * rules the API enforces) are tested on their own.
 */
import { z } from "@/lib/forms/zod";

import type { BookingSettings, BookingSettingsPatch } from "@/lib/api/types";
import { splitMinutes, toMinutes, type TimeUnit } from "@/lib/format/units";

export const SLOT_INTERVALS = [5, 10, 15, 20, 30, 60] as const;
export const MAX_LEAD_MINUTES = 43200; // 30 days, the API's limit
export const MAX_CUTOFF_HOURS = 168; // 7 days, the API's (and database's) limit
export const MAX_HORIZON_DAYS = 730;

export const REVIEW_LINK_INVALID = "Enter a full address that starts with https://, with no user name in it.";
export const REVIEW_LINK_NEEDED = "Add your review link, or switch review requests off.";

/** A first check while typing; the API has the full rules (check_review_link). */
function isWebAddress(link: string): boolean {
  try {
    const url = new URL(link);
    return /^https:\/\/[^/\\]/i.test(link) && url.protocol === "https:" && !url.username && !url.password;
  } catch {
    return false;
  }
}

const number = (what: string) => z.number({ error: `Enter ${what} as a number.` });

export const settingsSchema = z
  .object({
    timezone: z.string().min(1, "Choose a timezone."),
    country_code: z.string(),
    leadValue: number("the lead time").min(0, "The lead time cannot be negative."),
    leadUnit: z.enum(["minutes", "hours", "days"]),
    horizonDays: number("the number of days")
      .int("Use whole days.")
      .min(1, "Allow booking at least 1 day ahead.")
      .max(MAX_HORIZON_DAYS, `At most ${MAX_HORIZON_DAYS} days (2 years).`),
    cutoffHours: number("the cutoff in hours")
      .min(0, "The cutoff cannot be negative.")
      .max(MAX_CUTOFF_HOURS, `At most ${MAX_CUTOFF_HOURS} hours (7 days).`)
      .refine((hours) => Number.isInteger(hours * 4), "Use steps of 15 minutes (0.25 hours)."),
    slotInterval: z.enum(SLOT_INTERVALS.map(String) as [string, ...string[]]),
    publicBooking: z.boolean(),
    ownerEmails: z.boolean(),
    reminderEmails: z.boolean(),
    reviewEmails: z.boolean(),
    reviewLink: z.string().trim().max(500, "Use at most 500 characters.").refine((link) => !link || isWebAddress(link), REVIEW_LINK_INVALID),
    noShowEmails: z.boolean(),
    summaryEmails: z.boolean(),
  })
  .superRefine((values, ctx) => {
    if (values.reviewEmails && !values.reviewLink) {
      ctx.addIssue({ code: "custom", path: ["reviewLink"], message: REVIEW_LINK_NEEDED });
    }
    const lead = toMinutes(values.leadValue, values.leadUnit as TimeUnit);
    const horizon = values.horizonDays * 1440;
    if (!Number.isFinite(lead) || !Number.isFinite(horizon)) return; // the field messages cover it
    if (lead > MAX_LEAD_MINUTES) {
      ctx.addIssue({ code: "custom", path: ["leadValue"], message: "At most 30 days." });
    } else if (lead >= horizon) {
      ctx.addIssue({ code: "custom", path: ["leadValue"], message: LEAD_TOO_LONG });
      ctx.addIssue({ code: "custom", path: ["horizonDays"], message: HORIZON_TOO_SHORT });
    }
    const cutoff = toMinutes(values.cutoffHours, "hours");
    if (Number.isFinite(cutoff) && cutoff > horizon) {
      ctx.addIssue({ code: "custom", path: ["cutoffHours"], message: CUTOFF_TOO_LONG });
    }
  });

export type SettingsValues = z.infer<typeof settingsSchema>;

export const LEAD_TOO_LONG = "The lead time must be shorter than how far ahead customers can book, or no slot is ever open.";
export const HORIZON_TOO_SHORT = "Customers must be able to book further ahead than the lead time.";
export const CUTOFF_TOO_LONG = "The cutoff cannot be longer than how far ahead customers can book, or online cancelling never works.";

/** The API's values in the form's units: 1440 minutes of lead -> 1 day. */
export function toForm(settings: BookingSettings): SettingsValues {
  const lead = splitMinutes(settings.min_lead_minutes, ["days", "hours"]);
  return {
    timezone: settings.timezone,
    country_code: settings.country_code ?? "",
    leadValue: lead.value,
    leadUnit: lead.unit,
    horizonDays: settings.booking_horizon_days,
    cutoffHours: settings.cancel_cutoff_minutes / 60,
    slotInterval: String(settings.slot_interval_minutes),
    publicBooking: settings.public_booking_enabled,
    ownerEmails: settings.owner_booking_emails,
    reminderEmails: settings.reminder_emails,
    reviewEmails: settings.review_request_emails,
    reviewLink: settings.review_link ?? "",
    noShowEmails: settings.no_show_emails,
    summaryEmails: settings.daily_summary_emails,
  };
}

/** Only what changed, in minutes. An empty object means nothing to save. */
export function toPatch(values: SettingsValues, current: BookingSettings): BookingSettingsPatch {
  const next = {
    timezone: values.timezone,
    country_code: values.country_code || null,
    min_lead_minutes: toMinutes(values.leadValue, values.leadUnit as TimeUnit),
    booking_horizon_days: values.horizonDays,
    cancel_cutoff_minutes: toMinutes(values.cutoffHours, "hours"),
    slot_interval_minutes: Number(values.slotInterval) as (typeof SLOT_INTERVALS)[number],
    public_booking_enabled: values.publicBooking,
    owner_booking_emails: values.ownerEmails,
    reminder_emails: values.reminderEmails,
    review_request_emails: values.reviewEmails,
    review_link: values.reviewLink.trim() || null,
    no_show_emails: values.noShowEmails,
    daily_summary_emails: values.summaryEmails,
  };
  const patch: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(next)) {
    if (current[key as keyof BookingSettings] !== value) patch[key] = value;
  }
  return patch as BookingSettingsPatch;
}

/** API field names -> form fields, for 422s on single fields. */
export const SERVER_FIELDS: Record<string, keyof SettingsValues> = {
  timezone: "timezone",
  country_code: "country_code",
  min_lead_minutes: "leadValue",
  booking_horizon_days: "horizonDays",
  cancel_cutoff_minutes: "cutoffHours",
  slot_interval_minutes: "slotInterval",
  public_booking_enabled: "publicBooking",
  owner_booking_emails: "ownerEmails",
  reminder_emails: "reminderEmails",
  review_request_emails: "reviewEmails",
  review_link: "reviewLink",
  no_show_emails: "noShowEmails",
  daily_summary_emails: "summaryEmails",
};

/** The API's combination errors (checked against stored values too), on the fields concerned. */
export const SERVER_CODES = {
  empty_booking_window: { leadValue: LEAD_TOO_LONG, horizonDays: HORIZON_TOO_SHORT },
  cancel_cutoff_beyond_horizon: { cutoffHours: CUTOFF_TOO_LONG },
  review_link_required: { reviewLink: REVIEW_LINK_NEEDED },
} as const;
