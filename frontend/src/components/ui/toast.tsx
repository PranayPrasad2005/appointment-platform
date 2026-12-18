"use client";

import { Toast as RadixToast } from "radix-ui";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import { cn } from "@/lib/cn";

type Tone = "neutral" | "success" | "danger";

export interface ToastInput {
  title: string;
  description?: string;
  tone?: Tone;
}

interface ToastItem extends ToastInput {
  id: number;
  open: boolean;
}

const ToastContext = createContext<((toast: ToastInput) => void) | null>(null);

const threads: Record<Tone, string> = {
  neutral: "bg-accent",
  success: "bg-success",
  danger: "bg-danger",
};

/**
 * Short confirmations ("Booking saved") that do not need an answer. Radix
 * announces them to screen readers; danger toasts interrupt (assertive),
 * others wait their turn. F8 moves focus to them. Anything the user must act
 * on belongs in the page (Notice) or a Dialog instead.
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);

  const show = useCallback((toast: ToastInput) => {
    setItems((current) => [...current.slice(-2), { ...toast, id: Date.now() + Math.random(), open: true }]);
  }, []);

  const close = useCallback((id: number) => {
    setItems((current) => current.map((item) => (item.id === id ? { ...item, open: false } : item)));
    // Leave time for the closing animation before removing it.
    setTimeout(() => setItems((current) => current.filter((item) => item.id !== id)), 200);
  }, []);

  return (
    <ToastContext.Provider value={show}>
      <RadixToast.Provider swipeDirection="right" duration={5000}>
        {children}
        {items.map((item) => {
          const tone = item.tone ?? "neutral";
          return (
            <RadixToast.Root
              key={item.id}
              open={item.open}
              onOpenChange={(open) => !open && close(item.id)}
              type={tone === "danger" ? "foreground" : "background"}
              className={cn(
                "relative flex items-start gap-2 overflow-hidden rounded-md border border-rule bg-surface py-1.5 pr-1.5 pl-2.5 text-ink shadow-overlay",
                "animate-[hl-rise_180ms_var(--ease-out)] data-[state=closed]:opacity-0 data-[state=closed]:transition-opacity",
                "data-[swipe=move]:translate-x-(--radix-toast-swipe-move-x) data-[swipe=end]:translate-x-(--radix-toast-swipe-end-x)",
              )}
            >
              <span aria-hidden="true" className={cn("absolute inset-y-0 left-0 w-0.5", threads[tone])} />
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <RadixToast.Title className="text-sm font-medium">{item.title}</RadixToast.Title>
                {item.description && (
                  <RadixToast.Description className="text-sm text-ink-muted">{item.description}</RadixToast.Description>
                )}
              </div>
              <RadixToast.Close
                aria-label="Dismiss"
                className="inline-flex size-3 shrink-0 items-center justify-center rounded-sm text-ink-muted hover:bg-sunken hover:text-ink"
              >
                <svg width="12" height="12" viewBox="0 0 14 14" fill="none" aria-hidden="true">
                  <path d="m3 3 8 8M11 3l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </RadixToast.Close>
            </RadixToast.Root>
          );
        })}
        <RadixToast.Viewport className="fixed inset-x-2 bottom-2 z-[60] flex flex-col gap-1 outline-none sm:inset-x-auto sm:right-3 sm:bottom-3 sm:w-[22rem]" />
      </RadixToast.Provider>
    </ToastContext.Provider>
  );
}

export function useToast(): (toast: ToastInput) => void {
  const show = useContext(ToastContext);
  if (!show) throw new Error("useToast needs <ToastProvider>");
  return useMemo(() => show, [show]);
}
