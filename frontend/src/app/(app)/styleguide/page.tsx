import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { Styleguide } from "./styleguide";

export const metadata: Metadata = { title: "Styleguide" };

/** Every component in every state, in both themes. Development only: 404 in production builds. */
export default function StyleguidePage() {
  if (process.env.NODE_ENV === "production") notFound();
  return <Styleguide />;
}
