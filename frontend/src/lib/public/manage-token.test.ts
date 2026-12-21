import { describe, expect, it } from "vitest";

import { manageTokenFrom } from "./manage-token";

describe("manageTokenFrom", () => {
  it("reads t from the fragment", () => {
    expect(manageTokenFrom("#t=tok_manage_0123456789abcdef")).toBe("tok_manage_0123456789abcdef");
  });

  it("refuses missing, short and overlong tokens", () => {
    expect(manageTokenFrom("")).toBeNull();
    expect(manageTokenFrom("#token=tok_manage_0123456789abcdef")).toBeNull();
    expect(manageTokenFrom("#t=short")).toBeNull();
    expect(manageTokenFrom(`#t=${"x".repeat(201)}`)).toBeNull();
  });
});
