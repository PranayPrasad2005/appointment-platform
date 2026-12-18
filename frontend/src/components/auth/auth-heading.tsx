import Link from "next/link";
import type { ReactNode } from "react";

export function AuthHeading({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="mb-4 flex flex-col gap-1">
      <h1 className="font-display text-2xl text-ink sm:text-3xl">{title}</h1>
      {children && <p className="text-ink-muted">{children}</p>}
    </header>
  );
}

export function TextLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} className="text-accent underline decoration-1 underline-offset-4 hover:text-accent-hover">
      {children}
    </Link>
  );
}
