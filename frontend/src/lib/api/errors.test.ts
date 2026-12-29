import { describe, expect, it } from "vitest";

import { PRODUCT_NAME } from "../product";
import { ApiError, apiErrorFrom, apiErrorFromResponse, networkError, userMessage } from "./errors";

describe("apiErrorFrom", () => {
  it("maps FastAPI 422 details to fields, dropping the location prefix", () => {
    const error = apiErrorFrom(422, {
      detail: [
        { loc: ["body", "email"], msg: "value is not a valid email address", type: "value_error" },
        { loc: ["body", "password"], msg: "String should have at least 10 characters", type: "string_too_short" },
        { loc: ["body", "business_name"], msg: "Field required", type: "missing" },
        { loc: ["body", "intervals", 0, "start_time"], msg: "Input should be a valid time", type: "time_parsing" },
        { loc: ["query", "from"], msg: "Input should be a valid date", type: "date_parsing" },
      ],
    });
    expect(error.code).toBe("validation_error");
    expect(error.fieldErrors).toEqual({
      email: "Value is not a valid email address.",
      password: "String should have at least 10 characters.",
      business_name: "This field is required.",
      "intervals.0.start_time": "Input should be a valid time.",
      from: "Input should be a valid date.",
    });
    expect(error.formError).toBeUndefined();
  });

  it("puts errors on the whole body in formError and strips pydantic's prefix", () => {
    const error = apiErrorFrom(422, {
      detail: [{ loc: ["body"], msg: "Value error, intervals overlap on weekday 3", type: "value_error" }],
    });
    expect(error.formError).toBe("Intervals overlap on weekday 3.");
    expect(error.message).toBe("Intervals overlap on weekday 3.");
  });

  it("keeps extra body fields such as existing_id in details", () => {
    const error = apiErrorFrom(409, { detail: "a customer with this phone number already exists", code: "duplicate_phone", existing_id: "c-1" });
    expect(error.code).toBe("duplicate_phone");
    expect(error.detail("existing_id")).toBe("c-1");
    expect(error.details).toEqual({ existing_id: "c-1" });
    expect(apiErrorFrom(404, undefined).details).toEqual({});
  });

  it("keeps the backend's code and message", () => {
    const error = apiErrorFrom(422, { detail: "send a currency, or set the country", code: "currency_required" });
    expect(error).toMatchObject({ status: 422, code: "currency_required", message: "Send a currency, or set the country." });
  });

  it("explains 429 with the Retry-After seconds", () => {
    const error = apiErrorFrom(429, { detail: "too many attempts, try again later" }, new Headers({ "Retry-After": "42" }));
    expect(error).toMatchObject({ code: "rate_limited", retryAfterSeconds: 42, message: "Too many attempts. Try again in 42 seconds." });
    expect(apiErrorFrom(429, {}, new Headers({ "Retry-After": "1" })).message).toBe("Too many attempts. Try again in 1 second.");
    expect(apiErrorFrom(429, undefined).message).toBe("Too many attempts. Please wait a moment and try again.");
  });

  it("shows a 503 try_again message but hides other server details", () => {
    const tryAgain = apiErrorFrom(503, { detail: "the booking could not be completed right now", code: "try_again" }, new Headers({ "Retry-After": "1" }));
    expect(tryAgain).toMatchObject({ code: "try_again", retryAfterSeconds: 1, message: "The booking could not be completed right now." });
    const crash = apiErrorFrom(500, { detail: "Internal Server Error: psycopg.OperationalError ..." });
    expect(crash).toMatchObject({ code: "http_500", message: "Something went wrong on our side. Please try again in a moment." });
  });

  it("handles plain HTTPException details and unknown bodies", () => {
    expect(apiErrorFrom(401, { detail: "invalid email or password" })).toMatchObject({ code: "http_401", message: "Invalid email or password." });
    expect(apiErrorFrom(409, { code: "refresh_in_progress" })).toMatchObject({ code: "refresh_in_progress" });
    expect(apiErrorFrom(418, "<html>teapot</html>")).toMatchObject({ code: "http_418", message: "Something unexpected happened. Please try again." });
    expect(apiErrorFrom(422, { detail: [{ nonsense: true }] }).code).toBe("http_422");
  });

  it("reads a Response body, including a non-JSON one", async () => {
    const fromJson = await apiErrorFromResponse(new Response(JSON.stringify({ detail: "x", code: "slot_taken" }), { status: 409 }));
    expect(fromJson.code).toBe("slot_taken");
    const fromHtml = await apiErrorFromResponse(new Response("<h1>Bad gateway</h1>", { status: 502 }));
    expect(fromHtml).toMatchObject({ code: "http_502", status: 502 });
  });
});

describe("networkError and userMessage", () => {
  it("say what to do", () => {
    const error = networkError(new TypeError("Failed to fetch"));
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0, code: "network_error" });
    expect(userMessage(error)).toBe(`Can't reach ${PRODUCT_NAME}. Check your connection and try again.`);
    expect(userMessage(new Error("boom"))).toBe("Something unexpected happened. Please try again.");
  });
});
