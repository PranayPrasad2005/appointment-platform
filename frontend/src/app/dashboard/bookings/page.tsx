import type { Metadata } from "next";

import { ComingSoon } from "../coming-soon";

export const metadata: Metadata = { title: "Bookings" };

export default function BookingsPage() {
  return (
    <ComingSoon
      title="Bookings"
      description="Every booking, upcoming and past, with search and filters."
      next="You will be able to add a walk-in, cancel, and mark bookings completed or no-show here."
    />
  );
}
