import type { Metadata } from "next";

import { StaffDetail } from "./staff-detail";

export const metadata: Metadata = { title: "Team member" };

export default async function StaffPage({ params }: PageProps<"/dashboard/team/[staffId]">) {
  const { staffId } = await params;
  return <StaffDetail staffId={staffId} />;
}
