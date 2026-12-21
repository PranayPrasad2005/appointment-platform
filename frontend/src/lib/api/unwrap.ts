/**
 * Await an openapi-fetch call and return its data, or throw an ApiError.
 *     const me = await unwrap(api.GET("/auth/me"));
 *
 * Its own module so both clients share it: `api` (client.ts, with the session)
 * and `publicApi` (public-client.ts, without).
 */
import { ApiError, apiErrorFrom, networkError } from "./errors";

export async function unwrap<D>(call: Promise<{ data?: D; error?: unknown; response: Response }>): Promise<D> {
  let result: { data?: D; error?: unknown; response: Response };
  try {
    result = await call;
  } catch (cause) {
    throw cause instanceof ApiError ? cause : networkError(cause);
  }
  if (!result.response.ok) throw apiErrorFrom(result.response.status, result.error, result.response.headers);
  return result.data as D;
}
