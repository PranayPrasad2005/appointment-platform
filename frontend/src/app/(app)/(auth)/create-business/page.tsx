import type { Metadata } from "next";

import { CreateBusiness } from "./create-business";

export const metadata: Metadata = { title: "Create a business" };

export default function CreateBusinessPage() {
  return <CreateBusiness />;
}
