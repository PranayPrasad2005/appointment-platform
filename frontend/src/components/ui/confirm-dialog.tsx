"use client";

import type { ReactNode } from "react";

import { Button } from "./button";
import { Dialog, DialogClose, DialogContent } from "./dialog";
import { Notice } from "./notice";

/**
 * "Are you sure?" with the consequence spelled out. The confirm button shows
 * loading while the action runs; an error stays in the dialog so the owner
 * can try again or cancel.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  confirmLabel,
  tone = "primary",
  onConfirm,
  pending,
  error,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  confirmLabel: string;
  tone?: "primary" | "danger";
  onConfirm: () => void;
  pending?: boolean;
  error?: string | undefined;
}) {
  return (
    <Dialog open={open} onOpenChange={(next) => !pending && onOpenChange(next)}>
      <DialogContent
        title={title}
        description={description}
        footer={
          <>
            <DialogClose asChild>
              <Button variant="secondary" disabled={pending ?? false}>
                Keep as it is
              </Button>
            </DialogClose>
            <Button variant={tone} onClick={onConfirm} loading={pending ?? false}>
              {confirmLabel}
            </Button>
          </>
        }
      >
        {children}
        {error && <Notice tone="danger">{error}</Notice>}
      </DialogContent>
    </Dialog>
  );
}
