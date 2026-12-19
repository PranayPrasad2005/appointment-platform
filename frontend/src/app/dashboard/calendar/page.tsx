import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingBlock } from "@/components/ui/skeleton";

import { CalendarScreen } from "./calendar-screen";

export const metadata: Metadata = { title: "Calendar" };

export default function CalendarPage() {
  return (
    <Suspense fallback={<LoadingBlock label="Loading the calendar" />}>
      <CalendarScreen />
    </Suspense>
  );
}
