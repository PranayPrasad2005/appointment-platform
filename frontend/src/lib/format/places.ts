/**
 * Names for the codes the settings form offers. The codes and the
 * timezone-per-country lists come from the API (/booking-settings/options);
 * only the display names come from the browser (Intl.DisplayNames).
 */
import type { BookingOptions } from "../api/types";
import type { ComboboxOption } from "@/components/ui/combobox";

let regionNames: Intl.DisplayNames | undefined;

export function countryName(code: string): string {
  try {
    regionNames ??= new Intl.DisplayNames(["en-IN"], { type: "region" });
    return regionNames.of(code) ?? code;
  } catch {
    return code;
  }
}

/** "GMT+5:30" for Asia/Kolkata at `at`; "" if the browser does not know the zone. */
export function utcOffset(timeZone: string, at: Date = new Date()): string {
  try {
    const part = new Intl.DateTimeFormat("en-GB", { timeZone, timeZoneName: "shortOffset" })
      .formatToParts(at)
      .find((p) => p.type === "timeZoneName");
    return part?.value ?? "";
  } catch {
    return "";
  }
}

export function countryOptions(options: BookingOptions): ComboboxOption[] {
  return options.countries
    .map((country) => ({
      value: country.code,
      label: countryName(country.code),
      keywords: `${country.code} ${country.currency ?? ""}`,
      ...(country.currency ? { detail: `Prices in ${country.currency}` } : {}),
    }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** "Asia/Kolkata" -> label "Kolkata", detail "Asia · GMT+5:30 · India". Searchable by country name too. */
export function timezoneOptions(options: BookingOptions, current?: string): ComboboxOption[] {
  const countriesOf = new Map<string, string[]>();
  for (const country of options.countries) {
    for (const zone of country.timezones) countriesOf.set(zone, [...(countriesOf.get(zone) ?? []), countryName(country.code)]);
  }
  const zones = current && !options.timezones.includes(current) ? [...options.timezones, current] : options.timezones;
  return zones.map((zone) => {
    const parts = zone.split("/");
    const city = (parts.at(-1) ?? zone).replace(/_/g, " ");
    const region = parts.length > 1 ? parts.slice(0, -1).join("/").replace(/_/g, " ") : "";
    const countries = countriesOf.get(zone) ?? [];
    return {
      value: zone,
      label: region ? `${city} (${region})` : city,
      keywords: `${zone} ${countries.join(" ")}`,
      detail: [utcOffset(zone), ...countries].filter(Boolean).join(" · "),
    };
  });
}
