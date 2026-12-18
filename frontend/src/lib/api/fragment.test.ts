import { describe, expect, it } from "vitest";

import { takeFragmentToken, tokenFromFragment } from "./fragment";

describe("tokenFromFragment", () => {
  it.each([
    ["#token=abc123", "abc123"],
    ["token=abc123", "abc123"],
    ["#token=a%2Bb%3D", "a+b="],
    ["#other=1&token=xyz", "xyz"],
    ["", null],
    ["#", null],
    ["#token=", null],
    ["#t=abc", null],
    [`#token=${"x".repeat(201)}`, null],
  ])("%s -> %s", (hash, expected) => {
    expect(tokenFromFragment(hash)).toBe(expected);
  });
});

describe("takeFragmentToken", () => {
  it("reads the token and removes the fragment from the address and history", () => {
    window.history.replaceState(null, "", "/reset-password?from=email#token=secret-token");
    expect(takeFragmentToken()).toBe("secret-token");
    expect(window.location.hash).toBe("");
    expect(window.location.pathname + window.location.search).toBe("/reset-password?from=email");
    expect(takeFragmentToken()).toBeNull();
  });
});
