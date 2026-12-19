import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingBlock } from "@/components/ui/skeleton";

import { NewBooking } from "./new-booking";

export const metadata: Metadata = { title: "New booking" };

export default function NewBookingPage() {
  return (
    <Suspense fallback={<LoadingBlock label="Loading" />}>
      <NewBooking />
    </Suspense>
  );
}
