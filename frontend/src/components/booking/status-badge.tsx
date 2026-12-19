import { Badge } from "@/components/ui/badge";
import { STATUS_LABELS } from "@/lib/booking/rules";

const tones = { confirmed: "accent", completed: "success", no_show: "warning", cancelled: "danger" } as const;

export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={tones[status as keyof typeof tones] ?? "neutral"}>{STATUS_LABELS[status] ?? status}</Badge>;
}
