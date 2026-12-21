import { AppProviders } from "@/lib/session/provider";

/**
 * Everything a signed-in (or signing-in) user sees: the sign-in screens, the
 * dashboard and the styleguide. Only these load the session layer, which
 * restores a session from the refresh cookie on its first render.
 *
 * The public booking pages (/book) live outside this group on purpose: a
 * customer's browser never runs the refresh, token-store or session code.
 */
export default function AppLayout({ children }: LayoutProps<"/">) {
  return <AppProviders>{children}</AppProviders>;
}
