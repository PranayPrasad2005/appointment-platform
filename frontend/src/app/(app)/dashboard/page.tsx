import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingBlock } from "@/components/ui/skeleton";

import { Today } from "./today";

export const metadata: Metadata = { title: "Today" };

export default function TodayPage() {
  return (
    <Suspense fallback={<LoadingBlock label="Loading today" />}>
      <Today />
    </Suspense>
  );
}
