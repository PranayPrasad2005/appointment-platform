/**
 * Money arrives from the API in minor units (paise for INR: 49950 = ₹499.50)
 * and goes back the same way. Prices are typed in major units ("499.50").
 *
 * Conversions use the digits of the string, never floating-point arithmetic:
 * 19.99 * 100 is 1998.9999999999998 in JavaScript, which would store ₹19.98.
 * The number of minor digits comes from Intl per currency (INR 2, JPY 0,
 * KWD 3). Display uses en-IN grouping: ₹1,23,456.50.
 */
import { LOCALE } from "./datetime";

const formats = new Map<string, Intl.NumberFormat>();

function currencyFormat(currency: string): Intl.NumberFormat {
  let format = formats.get(currency);
  if (!format) {
    format = new Intl.NumberFormat(LOCALE, { style: "currency", currency });
    formats.set(currency, format);
  }
  return format;
}

/** How many minor digits the currency has: INR 2, JPY 0, KWD 3. */
export function minorDigits(currency: string): number {
  return currencyFormat(currency).resolvedOptions().maximumFractionDigits ?? 2;
}

/** 49950, "INR" -> "₹499.50" */
export function formatMoney(minor: number, currency: string): string {
  const digits = minorDigits(currency);
  return currencyFormat(currency).format(minor / 10 ** digits);
}

/** "INR" -> "₹", "AED" -> "AED" (whatever en-IN shows before the amount). */
export function currencySymbol(currency: string): string {
  return currencyFormat(currency).formatToParts(0).find((part) => part.type === "currency")?.value ?? currency;
}

/** True when the text is a valid amount for the currency: digits, optionally a point and up to its minor digits. */
export function isAmount(text: string, currency: string): boolean {
  return amountPattern(currency).test(clean(text));
}

function clean(text: string): string {
  return text.trim().replace(/[,\s]/g, "");
}

function amountPattern(currency: string): RegExp {
  const digits = minorDigits(currency);
  return digits ? new RegExp(`^\\d+(\\.\\d{0,${digits}})?$`) : /^\d+$/;
}

/** "499.5", "INR" -> 49950; "1,200" -> 120000. Throws on text that is not an amount (check isAmount first). */
export function toMinor(text: string, currency: string): number {
  const value = clean(text);
  if (!amountPattern(currency).test(value)) throw new RangeError(`not an amount in ${currency}: ${text}`);
  const digits = minorDigits(currency);
  const [whole = "0", fraction = ""] = value.split(".");
  return Number(whole + fraction.padEnd(digits, "0"));
}

/** 49950, "INR" -> "499.50"; 50000 -> "500" (no fraction when it is zero). For filling a price field. */
export function fromMinor(minor: number, currency: string): string {
  const digits = minorDigits(currency);
  if (!digits) return String(minor);
  const text = String(minor).padStart(digits + 1, "0");
  const whole = text.slice(0, -digits);
  const fraction = text.slice(-digits);
  return /^0+$/.test(fraction) ? whole : `${whole}.${fraction}`;
}
