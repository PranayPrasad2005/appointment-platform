import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingBlock } from "@/components/ui/skeleton";

import { BookingsScreen } from "./bookings-screen";

export const metadata: Metadata = { title: "Bookings" };

export default function BookingsPage() {
  return (
    <Suspense fallback={<LoadingBlock label="Loading bookings" />}>
      <BookingsScreen />
    </Suspense>
  );
}
