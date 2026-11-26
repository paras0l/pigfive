import { PUBLIC_ERROR_MESSAGES, type PublicErrorCode } from "./public-errors";

import { createClientToken } from "../ui/client-id";

export interface ApiErrorBody {
  code?: string;
  detail?: string;
  reason?: string;
  current_version?: number | null;
  provider?: string;
  can_switch_model?: boolean;
}

export class LearnerApiError extends Error {
  readonly code: PublicErrorCode | "UNKNOWN";
  readonly status: number;
  readonly detail: string | null;
  readonly currentVersion: number | null;
  readonly provider: string | null;
  readonly canSwitchModel: boolean;

  constructor(body: ApiErrorBody, status: number) {
    const knownCode = body.code && Object.hasOwn(PUBLIC_ERROR_MESSAGES, body.code);
    const code = knownCode ? (body.code as PublicErrorCode) : "UNKNOWN";
    const message =
      code === "UNKNOWN"
        ? `操作未完成（${status}）。草稿仍保留在此电脑。`
        : PUBLIC_ERROR_MESSAGES[code];
    super(message);
    this.name = "LearnerApiError";
    this.code = code;
    this.status = status;
    this.detail = body.detail ?? body.reason ?? null;
    this.currentVersion = body.current_version ?? null;
    this.provider = body.provider ?? null;
    this.canSwitchModel = body.can_switch_model ?? false;
  }
}

export function idempotencyKey(commandName: string): string {
  return `${commandName}:${createClientToken()}`;
}

export function fetchLearner(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  if (!headers.has("Accept")) headers.set("Accept", "application/json");
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  return fetch(`/api/learner${path}`, {
    ...init,
    cache: "no-store",
    headers,
  });
}

export async function readLearnerJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let body: ApiErrorBody = {};
    try {
      body = publicErrorBody(await response.json());
    } catch {
      // The public fallback message intentionally excludes an upstream response body.
    }
    throw new LearnerApiError(body, response.status);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function publicErrorBody(value: unknown): ApiErrorBody {
  if (!value || typeof value !== "object") return {};
  const body = value as Record<string, unknown>;
  return {
    code: typeof body.code === "string" ? body.code : undefined,
    detail: typeof body.detail === "string" ? body.detail : undefined,
    reason: typeof body.reason === "string" ? body.reason : undefined,
    current_version: typeof body.current_version === "number" ? body.current_version : null,
    provider: typeof body.provider === "string" ? body.provider : undefined,
    can_switch_model: body.can_switch_model === true,
  };
}

export async function learnerRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  return readLearnerJson<T>(await fetchLearner(path, init));
}

export function learnerCommand<T>(path: string, name: string, body: object): Promise<T> {
  return learnerRequest<T>(path, {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey(name) },
    body: JSON.stringify(body),
  });
}
