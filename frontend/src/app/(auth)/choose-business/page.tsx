import type { Metadata } from "next";

import { ChooseBusiness } from "./choose-business";

export const metadata: Metadata = { title: "Choose a business" };

export default function ChooseBusinessPage() {
  return <ChooseBusiness />;
}
