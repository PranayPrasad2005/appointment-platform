import { PublicProviders } from "@/lib/public/providers";

/**
 * The public booking pages. Outside the (app) group, so no session code is
 * loaded here: no refresh, no token store, no restore on first render.
 */
export default function BookLayout({ children }: LayoutProps<"/book">) {
  return <PublicProviders>{children}</PublicProviders>;
}
