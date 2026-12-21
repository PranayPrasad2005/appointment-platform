import { DashboardFrame } from "./dashboard-frame";

export default function DashboardLayout({ children }: LayoutProps<"/dashboard">) {
  return <DashboardFrame>{children}</DashboardFrame>;
}
