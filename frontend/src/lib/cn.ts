/** Joins class names, skipping false/undefined: cn("a", isOpen && "b"). */
export function cn(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(" ");
}
