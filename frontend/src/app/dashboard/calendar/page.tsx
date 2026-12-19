import type { Metadata } from "next";

import { ComingSoon } from "../coming-soon";

export const metadata: Metadata = { title: "Calendar" };

export default function CalendarPage() {
  return (
    <ComingSoon
      title="Calendar"
      description="Your team's week at a glance, by staff member."
      next="Bookings will show here by day and week, with time off and holidays shaded. Until then, set up your services and team so customers can book."
    />
  );
}
