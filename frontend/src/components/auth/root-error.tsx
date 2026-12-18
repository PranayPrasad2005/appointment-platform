import { Notice } from "@/components/ui/notice";

/** The form-level error from applyServerErrors (errors.root.server), above the submit button. */
export function RootError({ message }: { message?: string | undefined }) {
  return message ? <Notice tone="danger">{message}</Notice> : null;
}
