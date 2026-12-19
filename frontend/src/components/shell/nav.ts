import type { IconName } from "./icons";

export interface NavItem {
  href: string;
  label: string;
  icon: IconName;
  /** On phones: in the bottom bar (true) or under "More". */
  primary?: boolean;
  group: "day" | "setup";
  /** Hidden from staff, whom the API refuses (customers are owner and manager only). */
  managersOnly?: boolean;
}

export const NAV: NavItem[] = [
  { href: "/dashboard", label: "Today", icon: "today", primary: true, group: "day" },
  { href: "/dashboard/calendar", label: "Calendar", icon: "calendar", primary: true, group: "day" },
  { href: "/dashboard/bookings", label: "Bookings", icon: "bookings", primary: true, group: "day" },
  { href: "/dashboard/customers", label: "Customers", icon: "customers", group: "day", managersOnly: true },
  { href: "/dashboard/services", label: "Services", icon: "services", group: "setup" },
  { href: "/dashboard/team", label: "Team", icon: "team", group: "setup" },
  { href: "/dashboard/settings", label: "Settings", icon: "settings", group: "setup" },
];

/** Today matches only /dashboard itself; the others match their subpages too (/dashboard/team/123). */
export function isActive(item: NavItem, pathname: string): boolean {
  if (item.href === "/dashboard") return pathname === "/dashboard";
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}

/** The items a role sees. */
export function navFor(canManage: boolean): NavItem[] {
  return NAV.filter((item) => canManage || !item.managersOnly);
}
