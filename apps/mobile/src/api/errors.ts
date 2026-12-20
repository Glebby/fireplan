/** An API failure with the HTTP status (0 = network error) and a human-readable message. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function isApiError(error: unknown, status?: number): error is ApiError {
  return error instanceof ApiError && (status === undefined || error.status === status);
}

/** Extracts FastAPI's `detail` (a string, or a list of validation errors) from an error body. */
export function detailMessage(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((item: unknown) =>
          item && typeof item === "object" && "msg" in item
            ? String((item as { msg: unknown }).msg).replace(/^Value error, /, "")
            : String(item),
        )
        .join("; ");
    }
  }
  if (typeof body === "string" && body) return body;
  return `Request failed (HTTP ${status})`;
}

interface FetchResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** Awaits an openapi-fetch call and returns its data, throwing `ApiError` on failure. */
export async function unwrap<T>(request: Promise<FetchResult<T>>): Promise<T> {
  let result: FetchResult<T>;
  try {
    result = await request;
  } catch {
    throw new ApiError(0, "Can't reach the fireplan server. Check that it is running.");
  }
  if (!result.response.ok) {
    throw new ApiError(result.response.status, detailMessage(result.error, result.response.status));
  }
  return result.data as T;
}

/** Message to show the user for any thrown value. */
export function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}
