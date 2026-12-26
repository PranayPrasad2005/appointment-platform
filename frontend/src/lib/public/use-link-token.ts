"use client";

import { useSyncExternalStore } from "react";

import { manageTokenFrom } from "./manage-token";

export type LinkToken = { state: "reading" } | { state: "missing" } | { state: "found"; token: string };

const READING: LinkToken = { state: "reading" };
let cached: { hash: string; value: LinkToken } | undefined;

function readToken(): LinkToken {
  const hash = window.location.hash;
  if (!cached || cached.hash !== hash) {
    const token = manageTokenFrom(hash);
    cached = { hash, value: token ? { state: "found", token } : { state: "missing" } };
  }
  return cached.value;
}

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

/** The token of a reusable link (manage, unsubscribe): "reading" until hydrated, then #t=, left in the address bar. */
export function useLinkToken(): LinkToken {
  return useSyncExternalStore(subscribe, readToken, () => READING);
}
