// WEB-T11 criterion 3: every API request carries the access token, and a 401 sends the
// student back to sign in. Shapes come from the generated types (criterion 9).
import type { paths } from "./api-types.gen";

type Method = "get" | "put" | "post" | "delete";
type Path = Extract<keyof paths, string>;
type JsonBody<P extends Path, M extends Method> = paths[P] extends Record<M, infer Op>
  ? Op extends { requestBody?: { content: { "application/json": infer B } } }
    ? B
    : never
  : never;

/**
 * Fill a schema path's `{name}` placeholders, URL-encoding each value. The result keeps the
 * schema path's type, so `request` still checks the method and body against that path.
 */
export function pathWith<P extends Path>(path: P, params: Record<string, string>): P {
  return path.replace(/\{([^}]+)\}/g, (_whole, name: string) => {
    const value = params[name];
    if (value === undefined) throw new Error(`No value for {${name}} in ${path}`);
    return encodeURIComponent(value);
  }) as P;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

export interface ApiDeps {
  baseUrl: string;
  getAccessToken: () => Promise<string | null>;
  /** Called when there is no token, or the API answers 401. */
  onUnauthorized: () => void;
  fetch?: typeof fetch;
}

export interface Api {
  request<P extends Path, M extends Method>(method: M, path: P, body?: JsonBody<P, M>): Promise<unknown>;
  getMe(): Promise<unknown>;
}

export function createApi(deps: ApiDeps): Api {
  const doFetch = deps.fetch ?? ((input: RequestInfo | URL, init?: RequestInit) => fetch(input, init));

  async function request(method: string, path: string, body?: unknown): Promise<unknown> {
    const token = await deps.getAccessToken();
    if (!token) {
      deps.onUnauthorized();
      throw new ApiError(401, "unauthorized", "Sign in to continue.");
    }
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const response = await doFetch(`${deps.baseUrl}${path}`, {
      method: method.toUpperCase(),
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (response.status === 401) {
      deps.onUnauthorized();
      throw new ApiError(401, "unauthorized", "Sign in to continue.");
    }
    const text = await response.text();
    const payload: unknown = text ? JSON.parse(text) : null;
    if (!response.ok) {
      const error = (payload as { error?: { code?: string; message?: string } } | null)?.error;
      throw new ApiError(response.status, error?.code ?? "error", error?.message ?? "Something went wrong.");
    }
    return payload;
  }

  return {
    request: (method, path, body) => request(method, path, body),
    getMe: () => request("get", "/me"),
  };
}
