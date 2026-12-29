/**
 * One error type for every failed API call, so screens switch on `code` and
 * show `message`, and never parse response text themselves.
 *
 * Codes:
 * - a backend code when the body has one (`slot_taken`, `refresh_in_progress`, ...)
 * - `validation_error`: FastAPI 422 with per-field messages in `fieldErrors`
 * - `rate_limited`: 429; `retryAfterSeconds` from the Retry-After header
 * - `network_error`: the request never got an answer
 * - `http_<status>`: anything else
 *
 * `details` holds any other fields of the body, e.g. `existing_id` with
 * `duplicate_phone`, so a screen can link to the customer who has that phone.
 */
import { PRODUCT_NAME } from "../product";

export type FieldErrors = Record<string, string>;

export interface ApiErrorInit {
  status: number;
  code: string;
  message: string;
  fieldErrors?: FieldErrors;
  formError?: string | undefined;
  retryAfterSeconds?: number | undefined;
  details?: Record<string, unknown>;
}

export class ApiError extends Error {
  override readonly name = "ApiError";
  readonly status: number;
  readonly code: string;
  readonly fieldErrors: FieldErrors;
  readonly formError: string | undefined;
  readonly retryAfterSeconds: number | undefined;
  readonly details: Record<string, unknown>;

  constructor(init: ApiErrorInit) {
    super(init.message);
    this.status = init.status;
    this.code = init.code;
    this.fieldErrors = init.fieldErrors ?? {};
    this.formError = init.formError;
    this.retryAfterSeconds = init.retryAfterSeconds;
    this.details = init.details ?? {};
  }

  /** A string field of the body other than detail and code, e.g. `existing_id`. */
  detail(name: string): string | undefined {
    const value = this.details[name];
    return typeof value === "string" ? value : undefined;
  }
}

const SERVER_TROUBLE = "Something went wrong on our side. Please try again in a moment.";
const UNEXPECTED = "Something unexpected happened. Please try again.";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** "invalid email or password" -> "Invalid email or password." */
function sentence(text: string): string {
  const trimmed = text.trim().replace(/^Value error,\s*/i, "");
  if (!trimmed) return trimmed;
  const capital = trimmed[0]!.toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(capital) ? capital : `${capital}.`;
}

function retryAfter(headers: Headers | undefined): number | undefined {
  const value = headers?.get("Retry-After");
  if (!value) return undefined;
  const seconds = Number(value);
  return Number.isFinite(seconds) && seconds >= 0 ? Math.ceil(seconds) : undefined;
}

interface ValidationItem {
  loc: (string | number)[];
  msg: string;
  type?: string;
}

function isValidationItem(value: unknown): value is ValidationItem {
  return isRecord(value) && Array.isArray(value.loc) && typeof value.msg === "string";
}

const LOCATIONS = new Set(["body", "query", "path", "header", "cookie"]);

function fieldMessage(item: ValidationItem): string {
  if (item.type === "missing") return "This field is required.";
  return sentence(item.msg);
}

/** FastAPI's 422 list -> { "email": "...", "intervals.0.start_time": "..." } plus errors on the whole body. */
function validationErrors(items: ValidationItem[]): { fieldErrors: FieldErrors; formError: string | undefined } {
  const fieldErrors: FieldErrors = {};
  const formErrors: string[] = [];
  for (const item of items) {
    const path = item.loc.filter((part, index) => !(index === 0 && LOCATIONS.has(String(part)))).join(".");
    if (path) fieldErrors[path] ??= fieldMessage(item);
    else formErrors.push(sentence(item.msg));
  }
  return { fieldErrors, formError: formErrors.length ? formErrors.join(" ") : undefined };
}

/** Builds the ApiError for a response that was not ok. `body` is the parsed JSON (or undefined). */
export function apiErrorFrom(status: number, body: unknown, headers?: Headers): ApiError {
  const detail = isRecord(body) ? body.detail : undefined;
  const backendCode = isRecord(body) && typeof body.code === "string" ? body.code : undefined;
  const seconds = retryAfter(headers);
  const details = isRecord(body)
    ? Object.fromEntries(Object.entries(body).filter(([key]) => key !== "detail" && key !== "code"))
    : {};

  if (status === 422 && Array.isArray(detail) && detail.every(isValidationItem)) {
    const { fieldErrors, formError } = validationErrors(detail);
    return new ApiError({
      status,
      code: "validation_error",
      message: formError ?? "Some fields need attention.",
      fieldErrors,
      formError,
    });
  }
  if (status === 429) {
    return new ApiError({
      status,
      code: backendCode ?? "rate_limited",
      message:
        seconds !== undefined
          ? `Too many attempts. Try again in ${seconds} second${seconds === 1 ? "" : "s"}.`
          : "Too many attempts. Please wait a moment and try again.",
      retryAfterSeconds: seconds,
    });
  }
  const text = typeof detail === "string" && detail.trim() ? sentence(detail) : undefined;
  if (status >= 500) {
    // A 503 try_again has a helpful message of its own; other 5xx details are not for users.
    return new ApiError({
      status,
      code: backendCode ?? `http_${status}`,
      message: backendCode && text ? text : SERVER_TROUBLE,
      retryAfterSeconds: seconds,
      details,
    });
  }
  return new ApiError({
    status,
    code: backendCode ?? `http_${status}`,
    message: text ?? UNEXPECTED,
    retryAfterSeconds: seconds,
    details,
  });
}

/** Reads the JSON body (if any) of a failed Response and builds its ApiError. */
export async function apiErrorFromResponse(response: Response): Promise<ApiError> {
  let body: unknown;
  try {
    body = await response.clone().json();
  } catch {
    body = undefined;
  }
  return apiErrorFrom(response.status, body, response.headers);
}

export function networkError(cause?: unknown): ApiError {
  const error = new ApiError({
    status: 0,
    code: "network_error",
    message: `Can't reach ${PRODUCT_NAME}. Check your connection and try again.`,
  });
  if (cause !== undefined) Object.defineProperty(error, "cause", { value: cause });
  return error;
}

/** The message to show for anything a call might throw. */
export function userMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : UNEXPECTED;
}
