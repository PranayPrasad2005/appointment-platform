import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingBlock } from "@/components/ui/skeleton";

import { CustomersScreen } from "./customers-screen";

export const metadata: Metadata = { title: "Customers" };

export default function CustomersPage() {
  return (
    <Suspense fallback={<LoadingBlock label="Loading customers" />}>
      <CustomersScreen />
    </Suspense>
  );
}
