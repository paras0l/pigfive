import "server-only";

import { controlToken } from "./control-auth";

export class ControlApiError extends Error {
  constructor(readonly status: number, readonly code: string) {
    super(code);
    this.name = "ControlApiError";
  }
}

export async function controlRequest<T>(
  path: string, options: RequestInit = {}, timeoutMs = 5000,
): Promise<T> {
  const token = controlToken();
  if (!token) throw new ControlApiError(503, "control_not_configured");
  const base = (process.env.PIGFIVE_CONTROL_API_URL ?? "http://127.0.0.1:8105/control")
    .replace(/\/+$/, "");

  let response: Response;
  try {
    response = await fetch(`${base}/v1${path}`, {
      ...options,
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
        ...(options.body ? { "Content-Type": "application/json" } : {}),
      },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    throw new ControlApiError(503, "control_api_unreachable");
  }

  if (!response.ok) {
    throw new ControlApiError(response.status, "control_api_error");
  }
  return (await response.json()) as T;
}

export function controlGet<T>(path: string): Promise<T> {
  return controlRequest<T>(path);
}
