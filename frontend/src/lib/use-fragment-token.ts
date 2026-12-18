"use client";

import { useSyncExternalStore } from "react";

import { takeFragmentToken } from "./api/fragment";

export type FragmentToken = { state: "reading" } | { state: "missing" } | { state: "found"; token: string };

const READING: FragmentToken = { state: "reading" };
let cache: { path: string; value: FragmentToken } | undefined;

/**
 * The browser's value: read #token=... once per page, then remove it from the
 * address bar and history. Later reads (React renders more than once) return
 * the same remembered object until another fragment token arrives.
 */
function readInBrowser(): FragmentToken {
  const path = window.location.pathname;
  if (!cache || cache.path !== path || window.location.hash) {
    const token = takeFragmentToken();
    cache = { path, value: token ? { state: "found", token } : { state: "missing" } };
  }
  return cache.value;
}

const neverChanges = () => () => {};

/** "reading" on the server and during hydration, then the token (or "missing") in the browser. */
export function useFragmentToken(): FragmentToken {
  return useSyncExternalStore(neverChanges, readInBrowser, () => READING);
}
