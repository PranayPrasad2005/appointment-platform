"use client";

import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type Ref } from "react";

import { cn } from "@/lib/cn";

export interface ComboboxOption {
  value: string;
  label: string;
  /** Extra words to match on (e.g. "India" for Asia/Kolkata). */
  keywords?: string;
  /** Shown under the label in the list. */
  detail?: string;
}

export interface ComboboxProps {
  options: ComboboxOption[];
  value: string | null | undefined;
  onChange: (value: string) => void;
  /** Shown first, under their own heading, before the rest (e.g. the timezones of the chosen country). */
  suggested?: string[];
  suggestedLabel?: string;
  placeholder?: string;
  disabled?: boolean;
  id?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  "aria-required"?: true;
  className?: string;
  ref?: Ref<HTMLInputElement>;
  /** How many matches to render at once; typing narrows the list. */
  limit?: number;
}

function normalise(text: string): string {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[_/]+/g, " ");
}

/**
 * A searchable single choice for long lists (about 400 timezones, 245
 * countries), following the ARIA combobox pattern: the input has
 * role="combobox", the list role="listbox", and the highlighted option is
 * announced through aria-activedescendant while focus stays in the input.
 *
 * Keys: type to filter, Down/Up to move, Enter to choose, Esc to close (or
 * clear the typing), Home/End to jump. Leaving the field without choosing
 * puts the current value back, so the field never holds text that is not an
 * option.
 */
export function Combobox({
  options,
  value,
  onChange,
  suggested = [],
  suggestedLabel = "Suggested",
  placeholder = "Type to search…",
  disabled,
  className,
  ref,
  limit = 60,
  ...aria
}: ComboboxProps) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState<string | null>(null); // null: show the chosen label
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);

  const byValue = useMemo(() => new Map(options.map((option) => [option.value, option])), [options]);
  const selectedLabel = value ? (byValue.get(value)?.label ?? value) : "";

  const matches = useMemo(() => {
    const words = normalise(query ?? "").split(" ").filter(Boolean);
    const hit = (option: ComboboxOption) => {
      const text = normalise(`${option.label} ${option.value} ${option.keywords ?? ""}`);
      return words.every((word) => text.includes(word));
    };
    const suggestedSet = new Set(suggested);
    const top = words.length ? [] : suggested.map((v) => byValue.get(v)).filter((o): o is ComboboxOption => Boolean(o));
    // Best matches first: the label starts with the typing ("indi" -> India), then a word in it
    // starts with it (-> British Indian Ocean Territory), then anything else that contains it.
    const query_ = normalise(query ?? "").trim();
    const rank = (option: ComboboxOption) => {
      const label = normalise(option.label);
      if (label.startsWith(query_)) return 0;
      if (label.split(" ").some((word) => word.startsWith(words[0] ?? ""))) return 1;
      return 2;
    };
    const filtered = options.filter((option) => hit(option) && (words.length > 0 || !suggestedSet.has(option.value)));
    const rest = words.length
      ? filtered.map((option, i) => ({ option, i, r: rank(option) })).sort((a, b) => a.r - b.r || a.i - b.i).map((x) => x.option)
      : filtered;
    return { top, rest: rest.slice(0, limit), more: Math.max(0, rest.length - limit) };
  }, [query, options, suggested, byValue, limit]);

  const flat = useMemo(() => [...matches.top, ...matches.rest], [matches]);

  useEffect(() => {
    if (!open) return;
    listRef.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  function choose(option: ComboboxOption | undefined) {
    if (!option) return;
    onChange(option.value);
    setQuery(null);
    setOpen(false);
  }

  function openAt(index: number) {
    setOpen(true);
    setActive(Math.max(0, Math.min(index, flat.length - 1)));
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        if (!open) openAt(Math.max(0, flat.findIndex((option) => option.value === value)));
        else setActive((i) => Math.min(i + 1, flat.length - 1));
        break;
      case "ArrowUp":
        event.preventDefault();
        if (!open) openAt(0);
        else setActive((i) => Math.max(i - 1, 0));
        break;
      case "Home":
        if (open) {
          event.preventDefault();
          setActive(0);
        }
        break;
      case "End":
        if (open) {
          event.preventDefault();
          setActive(flat.length - 1);
        }
        break;
      case "Enter":
        if (open) {
          event.preventDefault(); // choose, do not submit the form
          choose(flat[active]);
        }
        break;
      case "Escape":
        if (open || query !== null) {
          event.preventDefault();
          event.stopPropagation(); // inside a dialog: close the list, not the dialog
          setOpen(false);
          setQuery(null);
        }
        break;
    }
  }

  const activeId = open && flat[active] ? `${listId}-${active}` : undefined;
  const renderOption = (option: ComboboxOption, i: number) => {
    const selected = option.value === value;
    return (
      <li
        key={`${i}-${option.value}`}
        id={`${listId}-${i}`}
        data-index={i}
        role="option"
        aria-selected={selected}
        onMouseDown={(event) => event.preventDefault()} // keep focus in the input
        onClick={() => choose(option)}
        onMouseMove={() => setActive(i)}
        className={cn(
          "flex cursor-pointer flex-col rounded-sm px-1 py-0.5",
          i === active && "bg-sunken",
          selected && "font-medium",
        )}
      >
        <span className="flex items-center justify-between gap-1">
          {option.label}
          {selected && (
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true" className="text-accent">
              <path d="m2.5 6.5 2.25 2L9.5 3.5" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          )}
        </span>
        {option.detail && <span className="text-sm text-ink-muted">{option.detail}</span>}
      </li>
    );
  };

  return (
    <div className={cn("relative", className)}>
      <input
        ref={ref}
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={activeId}
        autoComplete="off"
        spellCheck={false}
        disabled={disabled}
        placeholder={placeholder}
        value={query ?? selectedLabel}
        onChange={(event) => {
          setQuery(event.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={(event) => event.target.select()}
        onClick={() => !open && openAt(Math.max(0, flat.findIndex((option) => option.value === value)))}
        onBlur={() => {
          setOpen(false);
          setQuery(null);
        }}
        onKeyDown={onKeyDown}
        className={cn(
          "block h-5 w-full min-w-0 rounded-md border border-rule-strong bg-surface pr-4 pl-1.5 text-base text-ink",
          "placeholder:text-ink-muted transition-[border-color] duration-150 ease-out",
          "hover:border-ink-muted focus-visible:border-accent focus-visible:outline-offset-0",
          "disabled:cursor-not-allowed disabled:bg-sunken disabled:text-ink-muted",
          "aria-invalid:border-danger",
        )}
        {...aria}
      />
      <svg
        width="12"
        height="12"
        viewBox="0 0 12 12"
        fill="none"
        aria-hidden="true"
        className="pointer-events-none absolute top-1/2 right-1.5 -translate-y-1/2 text-ink-muted"
      >
        <path d="M3 4.5 6 7.5 9 4.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <ul
        ref={listRef}
        id={listId}
        role="listbox"
        hidden={!open}
        className="absolute inset-x-0 top-full z-30 mt-0.5 max-h-[18rem] overflow-y-auto rounded-md border border-rule bg-surface p-0.5 text-ink shadow-overlay"
      >
        {matches.top.length > 0 && (
          <li role="presentation" className="px-1 pt-0.5 pb-0.5 text-xs font-medium tracking-wide text-ink-muted uppercase">
            {suggestedLabel}
          </li>
        )}
        {matches.top.map((option, i) => renderOption(option, i))}
        {matches.top.length > 0 && matches.rest.length > 0 && <li role="presentation" className="my-0.5 h-px bg-rule" />}
        {matches.rest.map((option, i) => renderOption(option, matches.top.length + i))}
        {flat.length === 0 && (
          <li role="presentation" className="px-1 py-1 text-sm text-ink-muted">
            Nothing matches. Try another spelling.
          </li>
        )}
        {matches.more > 0 && (
          <li role="presentation" className="px-1 py-0.5 text-sm text-ink-muted">
            {matches.more} more: keep typing to narrow the list.
          </li>
        )}
      </ul>
    </div>
  );
}
