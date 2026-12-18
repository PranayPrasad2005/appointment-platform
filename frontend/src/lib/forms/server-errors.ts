/**
 * The one pattern for server errors in forms (auth now, dashboard forms next):
 *
 *     try { await save(values) }
 *     catch (error) { applyServerErrors(form, error) }
 *
 * - A 422 with per-field messages puts each message on its field, exactly
 *   where the zod messages appear.
 * - A field the form does not have, or any other error, becomes the form's
 *   root error (`errors.root.server`), shown above the submit button.
 * - `codeToField` puts errors that carry a code on a field, e.g.
 *   { invalid_phone: "phone" }.
 */
import type { FieldPath, FieldValues, UseFormReturn } from "react-hook-form";

import { ApiError, userMessage } from "../api/errors";

export function applyServerErrors<T extends FieldValues>(
  form: Pick<UseFormReturn<T>, "setError" | "getValues">,
  error: unknown,
  codeToField: Partial<Record<string, FieldPath<T>>> = {},
): void {
  const fields = new Set(Object.keys(form.getValues()));
  const rootMessages: string[] = [];

  if (error instanceof ApiError) {
    const mappedField = codeToField[error.code];
    if (mappedField) {
      form.setError(mappedField, { type: "server", message: error.message }, { shouldFocus: true });
      return;
    }
    let focused = false;
    for (const [path, message] of Object.entries(error.fieldErrors)) {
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
