import type { Metadata } from "next";

import { ComingSoon } from "../coming-soon";

export const metadata: Metadata = { title: "Customers" };

export default function CustomersPage() {
  return (
    <ComingSoon
      title="Customers"
      description="The people who book with you, found by name or phone number."
      next="Customers are created automatically when they book. Their list, history and notes will appear here."
    />
  );
}
