import type { ReactNode } from "react";

/** The top of every dashboard screen: an optional kicker, a serif title, a line of context and the main action. */
export function PageHeader({
  title,
  kicker,
  description,
  action,
}: {
  title: string;
  kicker?: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <header className="flex flex-col gap-2 border-b border-rule pb-3 sm:flex-row sm:items-end sm:justify-between">
      <div className="flex min-w-0 flex-col gap-0.5">
        {kicker && <div className="text-sm text-ink-muted">{kicker}</div>}
        <h1 className="font-display text-2xl text-ink sm:text-3xl">{title}</h1>
        {description && <div className="max-w-measure text-ink-muted">{description}</div>}
      </div>
      {action && <div className="flex shrink-0 flex-wrap gap-1">{action}</div>}
    </header>
  );
}

/** A titled section of a screen, separated by a rule. */
export function Section({
  title,
  description,
  action,
  children,
  id,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  id?: string;
}) {
  const headingId = id ? `${id}-title` : undefined;
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-2 border-t border-rule pt-3 first:border-t-0 first:pt-0 [header+&]:border-t-0 [header+&]:pt-0">
      <div className="flex flex-col gap-1 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex flex-col gap-0.5">
          <h2 id={headingId} className="font-display text-xl text-ink">
            {title}
          </h2>
          {description && <div className="max-w-measure text-sm text-ink-muted">{description}</div>}
        </div>
        {action && <div className="flex shrink-0 flex-wrap gap-1">{action}</div>}
      </div>
      {children}
    </section>
  );
}
