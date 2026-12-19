/**
 * The one pattern for server errors in forms:
 *
 *     try { await save(values) }
 *     catch (error) { applyServerErrors(form, error) }
 *
 * - A 422 with per-field messages puts each message on its field, exactly
 *   where the zod messages appear.
 * - A field the form does not have, or any other error, becomes the form's
 *   root error (`errors.root.server`), shown above the submit button.
 * - `codeToField` puts errors that carry a code on fields:
 *     { invalid_phone: "phone" }                       one field, the server's message
 *     { empty_booking_window: ["lead", "horizon"] }    several fields, the same message
 *     { empty_booking_window: { lead: "...", horizon: "..." } }   a message per field
 * - `fieldMap` names the form field for a server field when they differ
 *   (the form asks for hours, the API takes minutes):
 *     { min_lead_minutes: "leadValue" }, or a function of the server path
 *     ("intervals.3.end_time" -> the row it came from).
 */
import type { FieldPath, FieldValues, UseFormReturn } from "react-hook-form";

import { ApiError, userMessage } from "../api/errors";

export type CodeTarget<T extends FieldValues> = FieldPath<T> | FieldPath<T>[] | Partial<Record<FieldPath<T>, string>>;
export type FieldMap<T extends FieldValues> =
  | Partial<Record<string, FieldPath<T>>>
  | ((serverPath: string) => FieldPath<T> | undefined);

function targets<T extends FieldValues>(target: CodeTarget<T>, message: string): [FieldPath<T>, string][] {
  if (typeof target === "string") return [[target, message]];
  if (Array.isArray(target)) return target.map((field) => [field, message]);
  return Object.entries(target).map(([field, text]) => [field as FieldPath<T>, (text as string | undefined) ?? message]);
}

export function applyServerErrors<T extends FieldValues>(
  form: Pick<UseFormReturn<T>, "setError" | "getValues">,
  error: unknown,
  codeToField: Partial<Record<string, CodeTarget<T>>> = {},
  fieldMap: FieldMap<T> = {},
): void {
  const fields = new Set(Object.keys(form.getValues()));
  const rootMessages: string[] = [];
  const mapField = (path: string): string =>
    (typeof fieldMap === "function" ? fieldMap(path) : fieldMap[path]) ?? path;

  if (error instanceof ApiError) {
    const target = codeToField[error.code];
    if (target) {
      targets(target, error.message).forEach(([field, message], index) =>
        form.setError(field, { type: "server", message }, { shouldFocus: index === 0 }),
      );
      return;
    }
    let focused = false;
    for (const [serverPath, message] of Object.entries(error.fieldErrors)) {
      const path = mapField(serverPath);
      const top = path.split(".")[0] ?? path;
      if (fields.has(top)) {
        form.setError(path as FieldPath<T>, { type: "server", message }, { shouldFocus: !focused });
        focused = true;
      } else {
        rootMessages.push(message);
      }
    }
    if (error.formError) rootMessages.push(error.formError);
    if (!Object.keys(error.fieldErrors).length && !error.formError) rootMessages.push(error.message);
  } else {
    rootMessages.push(userMessage(error));
  }

  if (rootMessages.length) form.setError("root.server", { type: "server", message: rootMessages.join(" ") });
}
