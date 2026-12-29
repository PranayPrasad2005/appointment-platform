/**
 * An "Add to calendar" file (iCalendar, RFC 5545), built in the browser.
 *
 * The event carries the business's timezone, not the device's: DTSTART and
 * DTEND are local times with TZID=<the business's zone>, and the file includes
 * a VTIMEZONE for that zone. Calendar apps then show the booking at the right
 * moment wherever the phone is, and label it with the business's zone.
 *
 * A VTIMEZONE normally lists a zone's whole daylight-saving history; we have
 * no rule database in the browser, only Intl's offsets. A single observance
 * with the offset in force at the booking is valid and exact for this one
 * event. If the clocks change during the booking (start and end offsets
 * differ), the file uses plain UTC times instead, which are always correct.
 */
import { offsetMinutes } from "../format/zoned";
import { PRODUCT_NAME } from "../product";

export interface IcsEvent {
  uid: string;
  start: string; // ISO instant
  end: string;
  timezone: string;
  summary: string;
  description?: string;
  location?: string;
  url?: string;
}

const MINUTE = 60_000;

function pad(n: number, width = 2): string {
  return String(n).padStart(width, "0");
}

/** The UTC fields of a Date as 20261221T043000. */
function stamp(date: Date): string {
  return (
    `${date.getUTCFullYear()}${pad(date.getUTCMonth() + 1)}${pad(date.getUTCDate())}` +
    `T${pad(date.getUTCHours())}${pad(date.getUTCMinutes())}${pad(date.getUTCSeconds())}`
  );
}

/** +0530, -0800 */
function offsetText(minutes: number): string {
  const sign = minutes < 0 ? "-" : "+";
  const abs = Math.abs(minutes);
  return `${sign}${pad(Math.floor(abs / 60))}${pad(abs % 60)}`;
}

/** Commas, semicolons, backslashes and newlines are escaped in TEXT values. */
export function escapeText(value: string): string {
  return value.replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n");
}

/** Lines longer than 75 octets continue on the next line after CRLF and a space; never inside a character. */
export function foldLine(line: string): string {
  const encoder = new TextEncoder();
  const parts: string[] = [];
  let current = "";
  let octets = 0;
  for (const char of line) {
    const size = encoder.encode(char).length;
    const limit = parts.length === 0 ? 75 : 74; // continuation lines start with one space
    if (octets + size > limit) {
      parts.push(current);
      current = "";
      octets = 0;
    }
    current += char;
    octets += size;
  }
  parts.push(current);
  return parts.join("\r\n ");
}

export function buildIcs(event: IcsEvent, now: Date = new Date()): string {
  const start = new Date(event.start);
  const end = new Date(event.end);
  const startOffset = offsetMinutes(start.getTime(), event.timezone);
  const endOffset = offsetMinutes(end.getTime(), event.timezone);
  const zoned = startOffset === endOffset;

  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", `PRODID:-//${PRODUCT_NAME}//Booking//EN`, "CALSCALE:GREGORIAN", "METHOD:PUBLISH"];
  if (zoned) {
    const offset = offsetText(startOffset);
    lines.push(
      "BEGIN:VTIMEZONE",
      `TZID:${event.timezone}`,
      "BEGIN:STANDARD",
      "DTSTART:19700101T000000",
      `TZOFFSETFROM:${offset}`,
      `TZOFFSETTO:${offset}`,
      "END:STANDARD",
      "END:VTIMEZONE",
    );
  }
  const local = (date: Date) => stamp(new Date(date.getTime() + startOffset * MINUTE));
  lines.push(
    "BEGIN:VEVENT",
    `UID:${event.uid}`,
    `DTSTAMP:${stamp(now)}Z`,
    zoned ? `DTSTART;TZID=${event.timezone}:${local(start)}` : `DTSTART:${stamp(start)}Z`,
    zoned ? `DTEND;TZID=${event.timezone}:${local(end)}` : `DTEND:${stamp(end)}Z`,
    `SUMMARY:${escapeText(event.summary)}`,
  );
  if (event.description) lines.push(`DESCRIPTION:${escapeText(event.description)}`);
  if (event.location) lines.push(`LOCATION:${escapeText(event.location)}`);
  if (event.url) lines.push(`URL:${event.url}`);
  lines.push("END:VEVENT", "END:VCALENDAR");
  return lines.map(foldLine).join("\r\n") + "\r\n";
}

/** Offers the file as a download ("booking.ics"); phones hand it to the calendar app. */
export function downloadIcs(text: string, filename = "booking.ics"): void {
  const url = URL.createObjectURL(new Blob([text], { type: "text/calendar;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
