import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";

/** A screen that arrives in a later step: a real page in the navigation, honest about what is missing. */
export function ComingSoon({ title, description, next }: { title: string; description: string; next: string }) {
  return (
    <>
      <PageHeader title={title} description={description} />
      <EmptyState title="Coming in the next update">{next}</EmptyState>
    </>
  );
}
