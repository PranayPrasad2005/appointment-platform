import { zodResolver } from "@hookform/resolvers/zod";
import { act, renderHook } from "@testing-library/react";
import { useForm } from "react-hook-form";
import { describe, expect, it } from "vitest";

import { apiErrorFrom, networkError } from "@/lib/api/errors";
import { PRODUCT_NAME } from "@/lib/product";

import { signupSchema, type SignupValues } from "./auth-schemas";
import { applyServerErrors } from "./server-errors";

function useSignupForm() {
  const form = useForm<SignupValues>({
    resolver: zodResolver(signupSchema),
    defaultValues: { email: "", password: "", business_name: "" },
  });
  // formState is a proxy: a form re-renders for errors only if they were read during render, as a page does.
  void form.formState.errors;
  return form;
}

describe("applyServerErrors", () => {
  it("puts 422 field messages on the same fields zod uses", () => {
    const { result } = renderHook(useSignupForm);
    const error = apiErrorFrom(422, {
      detail: [
        { loc: ["body", "email"], msg: "value is not a valid email address", type: "value_error" },
        { loc: ["body", "password"], msg: "String should have at least 10 characters", type: "string_too_short" },
      ],
    });
    act(() => applyServerErrors(result.current, error));
    const { errors } = result.current.formState;
    expect(errors.email).toMatchObject({ type: "server", message: "Value is not a valid email address." });
    expect(errors.password?.message).toBe("String should have at least 10 characters.");
    expect(errors.root?.server).toBeUndefined();
  });

  it("sends messages for fields the form does not have, and body errors, to the root", () => {
    const { result } = renderHook(useSignupForm);
    const error = apiErrorFrom(422, {
      detail: [
        { loc: ["body", "plan"], msg: "Extra inputs are not permitted", type: "extra_forbidden" },
        { loc: ["body"], msg: "Value error, something about the whole form", type: "value_error" },
      ],
    });
    act(() => applyServerErrors(result.current, error));
    expect(result.current.formState.errors.root?.server?.message).toBe(
      "Extra inputs are not permitted. Something about the whole form.",
    );
  });

  it("maps errors with a code onto a field when asked", () => {
    const { result } = renderHook(useSignupForm);
    const error = apiErrorFrom(422, { detail: "that is not a business name we accept", code: "bad_name" });
    act(() => applyServerErrors(result.current, error, { bad_name: "business_name" }));
    expect(result.current.formState.errors.business_name?.message).toBe("That is not a business name we accept.");
  });

  it("puts one coded error on several fields, with the server's or its own messages", () => {
    const { result } = renderHook(useSignupForm);
    const error = apiErrorFrom(422, { detail: "lead time must be shorter", code: "too_close" });
    act(() => applyServerErrors(result.current, error, { too_close: ["email", "password"] }));
    expect(result.current.formState.errors.email?.message).toBe("Lead time must be shorter.");
    expect(result.current.formState.errors.password?.message).toBe("Lead time must be shorter.");

    act(() =>
      applyServerErrors(result.current, error, { too_close: { email: "Shorter than the horizon.", business_name: "Or longer horizon." } }),
    );
    expect(result.current.formState.errors.email?.message).toBe("Shorter than the horizon.");
    expect(result.current.formState.errors.business_name?.message).toBe("Or longer horizon.");
  });

  it("maps server field names onto the form's own", () => {
    const { result } = renderHook(useSignupForm);
    const error = apiErrorFrom(422, {
      detail: [
        { loc: ["body", "min_lead_minutes"], msg: "Input should be less than or equal to 43200", type: "less_than_equal" },
        { loc: ["body", "intervals", 2, "end_time"], msg: "Bad time", type: "value_error" },
      ],
    });
    act(() =>
      applyServerErrors(result.current, error, {}, (path) =>
        path === "min_lead_minutes" ? "password" : path.startsWith("intervals.") ? "email" : undefined,
      ),
    );
    expect(result.current.formState.errors.password?.message).toBe("Input should be less than or equal to 43200.");
    expect(result.current.formState.errors.email?.message).toBe("Bad time.");
    expect(result.current.formState.errors.root?.server).toBeUndefined();

    const { result: other } = renderHook(useSignupForm);
    act(() => applyServerErrors(other.current, error, {}, { min_lead_minutes: "business_name" }));
    expect(other.current.formState.errors.business_name?.message).toBe("Input should be less than or equal to 43200.");
    expect(other.current.formState.errors.root?.server?.message).toBe("Bad time.");
  });

  it("shows other API errors, network trouble and surprises at the root", () => {
    const { result } = renderHook(useSignupForm);
    act(() => applyServerErrors(result.current, apiErrorFrom(401, { detail: "invalid email or password" })));
    expect(result.current.formState.errors.root?.server?.message).toBe("Invalid email or password.");
    act(() => applyServerErrors(result.current, networkError()));
    expect(result.current.formState.errors.root?.server?.message).toBe(
      `Can't reach ${PRODUCT_NAME}. Check your connection and try again.`,
    );
    act(() => applyServerErrors(result.current, new Error("boom")));
    expect(result.current.formState.errors.root?.server?.message).toBe("Something unexpected happened. Please try again.");
  });
});

describe("auth schemas", () => {
  it("mirror the backend's rules", () => {
    expect(signupSchema.safeParse({ email: "a@b.co", password: "short", business_name: "X" }).success).toBe(false);
    expect(signupSchema.safeParse({ email: "a@b.co", password: "long enough!", business_name: "  " }).success).toBe(false);
    expect(signupSchema.safeParse({ email: "a@b.co", password: "long enough!", business_name: "Asha" }).success).toBe(true);
  });
});
