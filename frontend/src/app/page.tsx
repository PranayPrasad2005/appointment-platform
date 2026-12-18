import { redirect } from "next/navigation";

export default function Home() {
  // The dashboard sends visitors who are not signed in on to /login.
  redirect("/dashboard");
}
