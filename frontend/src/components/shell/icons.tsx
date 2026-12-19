/** Line icons for the navigation, drawn on a 20px grid with the same 1.5px stroke as the wordmark. */
import type { ReactNode } from "react";

function Icon({ children }: { children: ReactNode }) {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      {children}
    </svg>
  );
}

export const icons = {
  today: (
    <Icon>
      <circle cx="10" cy="10" r="7.25" />
      <path d="M10 6v4l2.5 1.5" />
    </Icon>
  ),
  calendar: (
    <Icon>
      <rect x="3" y="4.5" width="14" height="12" rx="1.5" />
      <path d="M3 8.5h14M7 3v3M13 3v3" />
    </Icon>
  ),
  bookings: (
    <Icon>
      <path d="M5 4.5h10M5 8.5h10M5 12.5h10M5 16.5h6" />
    </Icon>
  ),
  customers: (
    <Icon>
      <circle cx="10" cy="7" r="3" />
      <path d="M4 16.5c.8-3 3.2-4.5 6-4.5s5.2 1.5 6 4.5" />
    </Icon>
  ),
  services: (
    <Icon>
      <path d="M4 5.5h12v10H4z" />
      <path d="M7 9h6M7 12h4" />
    </Icon>
  ),
  team: (
    <Icon>
      <circle cx="7.5" cy="7.5" r="2.5" />
      <circle cx="13.5" cy="8.5" r="2" />
      <path d="M3 16c.6-2.6 2.4-4 4.5-4s3.9 1.4 4.5 4M12.5 12.2c1.9-.2 3.6.9 4.5 3.3" />
    </Icon>
  ),
  settings: (
    <Icon>
      <path d="M4 6h7M15 6h1M4 14h1M9 14h7" />
      <circle cx="13" cy="6" r="2" />
      <circle cx="7" cy="14" r="2" />
    </Icon>
  ),
  more: (
    <Icon>
      <path d="M4 6h12M4 10h12M4 14h12" />
    </Icon>
  ),
};

export type IconName = keyof typeof icons;
