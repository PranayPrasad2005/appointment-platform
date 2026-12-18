import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

import { Button } from "./button";

export interface Column<T> {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  /** "end" for numbers, times and prices (also makes digits line up). */
  align?: "start" | "end";
  className?: string;
}

export interface DataTableProps<T> {
  /** Names the table for screen readers; shown above it unless hidden. */
  caption: string;
  hideCaption?: boolean;
  columns: Column<T>[];
  rows: T[] | undefined;
  rowKey: (row: T) => string;
  loading?: boolean;
  error?: { message: string; onRetry?: () => void } | undefined;
  empty?: { title: string; description?: ReactNode; action?: ReactNode };
  className?: string;
}

/**
 * A plain, semantic table with its loading, error and empty states built in.
 * Rows are separated by fine rules (the ledger), not boxed in cards. On narrow
 * screens it scrolls sideways inside its own frame.
 */
export function DataTable<T>({
  caption,
  hideCaption,
  columns,
  rows,
  rowKey,
  loading,
  error,
  empty = { title: "Nothing here yet" },
  className,
}: DataTableProps<T>) {
  const span = columns.length;
  let body: ReactNode;

  if (loading) {
    body = [0, 1, 2].map((i) => (
      <tr key={i} aria-hidden="true">
        {columns.map((column) => (
          <td key={column.key} className="border-b border-rule px-2 py-1.5">
            <span className="block h-2 w-3/4 animate-[hl-pulse_1.4s_ease-in-out_infinite] rounded-sm bg-sunken" />
          </td>
        ))}
      </tr>
    ));
  } else if (error) {
    body = (
      <tr>
        <td colSpan={span} className="px-2 py-4">
          <div role="alert" className="flex flex-col items-start gap-1">
            <p className="font-medium text-ink">This list could not be loaded.</p>
            <p className="text-sm text-ink-muted">{error.message}</p>
            {error.onRetry && (
              <Button variant="secondary" size="sm" onClick={error.onRetry} className="mt-0.5">
                Try again
              </Button>
            )}
          </div>
        </td>
      </tr>
    );
  } else if (!rows?.length) {
    body = (
      <tr>
        <td colSpan={span} className="px-2 py-6">
          <div className="flex flex-col items-start gap-1">
            {/* Three short ruled lines: an empty page of the ledger. */}
            <span aria-hidden="true" className="flex flex-col gap-0.5">
              <span className="h-px w-6 bg-rule-strong" />
              <span className="h-px w-4 bg-rule" />
              <span className="h-px w-5 bg-rule" />
            </span>
            <p className="mt-1 font-display text-xl text-ink">{empty.title}</p>
            {empty.description && <p className="max-w-measure text-sm text-ink-muted">{empty.description}</p>}
            {empty.action && <div className="mt-1">{empty.action}</div>}
          </div>
        </td>
      </tr>
    );
  } else {
    body = rows.map((row) => (
      <tr key={rowKey(row)} className="transition-colors duration-150 hover:bg-sunken/60">
        {columns.map((column) => (
          <td
            key={column.key}
            className={cn(
              "border-b border-rule px-2 py-1.5 align-top",
              column.align === "end" && "tabular text-right",
              column.className,
            )}
          >
            {column.cell(row)}
          </td>
        ))}
      </tr>
    ));
  }

  return (
    <div className={cn("w-full overflow-x-auto rounded-md border border-rule bg-surface", className)}>
      <table className="w-full border-collapse text-left text-base" aria-busy={loading || undefined}>
        <caption className={cn("px-2 pt-2 pb-1 text-left text-sm font-medium text-ink-muted", hideCaption && "sr-only")}>
          {caption}
          {loading && <span className="sr-only"> (loading)</span>}
        </caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={cn(
                  "border-b border-rule-strong bg-sunken px-2 py-1 text-xs font-medium tracking-wide text-ink-muted uppercase",
                  column.align === "end" && "text-right",
                )}
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{body}</tbody>
      </table>
    </div>
  );
}
