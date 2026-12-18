"use client";

import { Label } from "radix-ui";
import { useId, type ReactNode } from "react";

import { cn } from "@/lib/cn";

/** Props a control needs to be tied to its label, hint and error. */
export interface ControlProps {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  "aria-required"?: true;
}

export interface FormFieldProps {
  label: ReactNode;
  /** Shown under the label: format help, what the value is used for. */
  hint?: ReactNode;
  /** The error message; also marks the control invalid. */
  error?: string | undefined;
  required?: boolean;
  className?: string;
  children: (control: ControlProps) => ReactNode;
}

/**
 * Label, hint, control and error, wired together for screen readers:
 * the label names the control, the hint and error describe it, and an error
 * sets aria-invalid. Use it for every form control:
 *
 *     <FormField label="Email" error={errors.email?.message}>
 *       {(control) => <Input type="email" {...control} {...register("email")} />}
 *     </FormField>
 */
export function FormField({ label, hint, error, required, className, children }: FormFieldProps) {
  const id = useId();
  const hintId = `${id}-hint`;
  const errorId = `${id}-error`;
  const describedBy = [hint ? hintId : undefined, error ? errorId : undefined].filter(Boolean).join(" ");

  const control: ControlProps = { id };
  if (describedBy) control["aria-describedby"] = describedBy;
  if (error) control["aria-invalid"] = true;
  if (required) control["aria-required"] = true;

  return (
    <div className={cn("flex flex-col gap-0.5", className)}>
      <Label.Root htmlFor={id} className="text-sm font-medium text-ink">
        {label}
        {required && (
          <span aria-hidden="true" className="text-ink-muted">
            {" "}
            *
          </span>
        )}
      </Label.Root>
      {hint && (
        <p id={hintId} className="text-sm text-ink-muted">
          {hint}
        </p>
      )}
      <div className="mt-0.5">{children(control)}</div>
      {error && (
        <p id={errorId} className="flex items-start gap-0.5 text-sm text-danger">
          <span aria-hidden="true">●</span>
          <span>{error}</span>
        </p>
      )}
    </div>
  );
}
