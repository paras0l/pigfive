import type { NextRequest } from "next/server";
import { NextResponse } from "next/server";

import {
  AG_UI_CONTENT_TYPE,
  agentTaskForPath,
} from "../../../../src/shared/api/learner-agent-protocol";
import {
  AGENT_TIMEOUT_MS,
  forwardIntensiveAgentRun,
  requestsIntensiveModules,
  requestsIntensiveSurface,
  streamLearnerAgentRun,
} from "../agent-stream";

interface RouteContext {
  params: Promise<{ path: string[] }>;
}

function upstreamTimeout(path: string[], isAgentTask: boolean): number {
  if (isAgentTask) return AGENT_TIMEOUT_MS;
  if (path.length === 3 && path.join("/") === "v1/auth/email-verifications") return 45_000;
  if (path.length === 4 && path[0] === "v1" && path[1] === "obsidian-sync" && path[3] === "wiki") {
    return 65_000;
  }
  if (path.join("/") === "v1/assets/vocabulary/extract") return 65_000;
  return 20_000;
}

async function forward(request: NextRequest, context: RouteContext): Promise<Response> {
  const baseUrl = process.env.PIGFIVE_LEARNER_API_URL?.trim() || "http://127.0.0.1:8105/learner";
  const { path } = await context.params;
  const upstreamUrl = new URL(`${baseUrl.replace(/\/$/, "")}/${path.join("/")}`);
  upstreamUrl.search = request.nextUrl.search;
  const headers = new Headers({ Accept: "application/json" });
  const contentType = request.headers.get("content-type");
  const idempotencyKey = request.headers.get("idempotency-key");
  const authorization = request.headers.get("authorization");
  const cookie = request.headers.get("cookie");
  if (contentType) headers.set("Content-Type", contentType);
  if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
  if (authorization) headers.set("Authorization", authorization);
  if (cookie) headers.set("Cookie", cookie);
  const body =
    request.method === "GET" || request.method === "HEAD" ? undefined : await request.text();
  const upstream = (signal: AbortSignal) =>
    fetch(upstreamUrl, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      signal,
    });
  const agentTask = request.method === "POST" ? agentTaskForPath(path) : null;
  if (
    agentTask &&
    request.headers
      .get("accept")
      ?.split(",")
      .some((type) => type.trim() === AG_UI_CONTENT_TYPE)
  ) {
    const intensiveAnalysis = path[3] === "annotations" && requestsIntensiveSurface(body);
    const streamRequest = {
      threadId: agentTask,
      requestSignal: request.signal,
      upstream,
      intensiveAnalysis,
    };
    if (intensiveAnalysis && requestsIntensiveModules(body)) {
      headers.set("Accept", `${AG_UI_CONTENT_TYPE}, application/json`);
      return forwardIntensiveAgentRun(streamRequest);
    }
    return streamLearnerAgentRun(streamRequest);
  }
  try {
    const timeout = upstreamTimeout(path, Boolean(agentTask));
    const response = await upstream(AbortSignal.any([request.signal, AbortSignal.timeout(timeout)]));
    const responseHeaders = new Headers({
      "Content-Type": response.headers.get("content-type") ?? "application/json",
    });
    if (agentTask) responseHeaders.set("Vary", "Accept");
    const setCookie = response.headers.get("set-cookie");
    if (setCookie) responseHeaders.set("Set-Cookie", setCookie);
    const retryAfter = response.headers.get("retry-after");
    if (retryAfter) responseHeaders.set("Retry-After", retryAfter);
    if (path[0] === "v1" && path[1] === "auth") responseHeaders.set("Cache-Control", "no-store");
    return new Response(response.body, {
      status: response.status,
      headers: responseHeaders,
    });
  } catch {
    return NextResponse.json(
      { code: "TEMPORARY_UNAVAILABLE", reason: "learner_api_unreachable" },
      { status: 503 },
    );
  }
}

export const GET = forward;
export const HEAD = forward;
export const POST = forward;
export const PUT = forward;
export const PATCH = forward;
export const DELETE = forward;
