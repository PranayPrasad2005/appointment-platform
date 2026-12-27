import { PublicProviders } from "@/lib/public/providers";

/** Outside the (app) group, like /book: the person has no login, so no session code is loaded. */
export default function UnsubscribeLayout({ children }: LayoutProps<"/unsubscribe">) {
  return <PublicProviders>{children}</PublicProviders>;
}
