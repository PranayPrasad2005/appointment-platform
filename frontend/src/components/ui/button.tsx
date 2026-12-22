"use client";

import { Slot } from "radix-ui";
import type { ButtonHTMLAttributes, Ref } from "react";

import { cn } from "@/lib/cn";
import { useHydrated } from "@/lib/use-hydrated";

import { Spinner } from "./spinner";

type Variant = "primary" | "secondary" | "ghost" | "danger";
type Size = "sm" | "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  /** Shows a spinner, keeps the button's width, and blocks further clicks. */
  loading?: boolean;
  /** Render the child (e.g. a Link) with button styling instead of a <button>. */
  asChild?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

const base =
  "relative inline-flex items-center justify-center gap-1 rounded-md font-medium whitespace-nowrap select-none " +
  "transition-[background-color,border-color,color] duration-150 ease-out";

const sizes: Record<Size, string> = {
  sm: "h-4 px-1.5 text-sm", // 32px
  md: "h-5 px-2 text-base", // 40px
  lg: "h-6 px-3 text-base", // 48px: the comfortable touch target for primary actions on phones
};

const variants: Record<Variant, string> = {
  primary: "bg-accent text-on-accent hover:bg-accent-hover",
  secondary: "border border-rule-strong bg-surface text-ink hover:bg-sunken",
  ghost: "text-ink hover:bg-sunken",
  danger: "bg-danger text-on-accent hover:opacity-90",
};

// Disabled looks flat and quiet in every variant; loading keeps its colour.
const disabledLook = "cursor-not-allowed bg-sunken text-ink-muted";

/**
 * A submit button stays disabled until React has hydrated the page. Before
 * that the form has no onSubmit yet, and the browser would send it by itself.
 * (A disabled submit button also stops Enter in a field from doing so.)
 */
export function Button({
  variant = "primary",
  size = "md",
  loading = false,
  asChild = false,
  disabled,
  className,
  children,
  type,
  ...props
}: ButtonProps) {
  const hydrated = useHydrated();
  const off = Boolean(disabled) || (type === "submit" && !hydrated);
  const inactive = off || loading;
  const look = off && !loading ? disabledLook : cn(variants[variant], loading && "cursor-progress");

  if (asChild) {
    return (
      <Slot.Root className={cn(base, sizes[size], look, className)} aria-disabled={inactive || undefined} {...props}>
        {children}
      </Slot.Root>
    );
  }

  return (
    <button
      type={type ?? "button"}
      className={cn(base, sizes[size], look, className)}
      disabled={inactive}
      aria-busy={loading || undefined}
      {...props}
    >
      {/* The label stays in the layout while loading, so the button does not change size. */}
      <span className={cn("inline-flex items-center gap-1", loading && "invisible")}>{children}</span>
      {loading && (
        <span className="absolute inset-0 inline-flex items-center justify-center">
          <Spinner />
        </span>
      )}
    </button>
  );
}
