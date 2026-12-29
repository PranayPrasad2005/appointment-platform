import Link from "next/link";

import { Wordmark } from "@/components/brand/wordmark";
import { PRODUCT_NAME } from "@/lib/product";

export default function NotFound() {
  return (
    <main id="main" className="mx-auto flex min-h-dvh max-w-measure flex-col justify-center gap-2 px-3 py-6">
      <Wordmark />
      <h1 className="mt-4 font-display text-3xl text-ink">This page is not in the book.</h1>
      <p className="text-ink-muted">The address may be mistyped, or the page has moved.</p>
      <p>
        <Link href="/" className="text-accent underline underline-offset-4 hover:text-accent-hover">
          Go to {PRODUCT_NAME}
        </Link>
      </p>
    </main>
  );
}
