/**
 * The label that names the business's timezone next to every time a
 * customer sees: "Kolkata time (GMT+5:30)". A customer booking from abroad
 * must not take 10:00 for their own 10:00.
 */
import { utcOffset } from "../format/places";

export function zoneCity(tz: string): string {
  return (tz.split("/").at(-1) ?? tz).replace(/_/g, " ");
}

export function zoneLabel(tz: string, at: Date = new Date()): string {
  const offset = utcOffset(tz, at);
  return offset ? `${zoneCity(tz)} time (${offset})` : `${zoneCity(tz)} time`;
}
