import { NextRequest } from "next/server";
import { afterEach, expect, it, vi } from "vitest";

import { DELETE, GET, HEAD, PATCH, POST, PUT } from "./route";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it("forwards an Obsidian plugin bearer credential to the learner API", async () => {
  vi.stubEnv("PIGFIVE_LEARNER_API_URL", "http://app:8000/learner");
  const upstream = vi.fn().mockResolvedValue(Response.json([]));
  vi.stubGlobal("fetch", upstream);

  const request = new NextRequest(
    "http://learner.example/api/learner/v1/obsidian-sync/obsync_1/exports",
    { headers: { Authorization: "Bearer plugin-secret" } },
  );
  const response = await GET(request, {
    params: Promise.resolve({
      path: ["v1", "obsidian-sync", "obsync_1", "exports"],
    }),
  });

  expect(response.status).toBe(200);
  expect(upstream).toHaveBeenCalledOnce();
  const [url, init] = upstream.mock.calls[0] as [URL, RequestInit];
  expect(url.toString()).toBe("http://app:8000/learner/v1/obsidian-sync/obsync_1/exports");
  expect(new Headers(init.headers).get("Authorization")).toBe("Bearer plugin-secret");
});

it.each([
  ["GET", GET],
  ["HEAD", HEAD],
  ["POST", POST],
  ["PUT", PUT],
  ["PATCH", PATCH],
  ["DELETE", DELETE],
])("forwards %s without changing its semantics", async (method, handler) => {
  vi.stubEnv("PIGFIVE_LEARNER_API_URL", "http://app:8000/learner");
  const upstream = vi.fn().mockResolvedValue(Response.json({ ok: true }));
  vi.stubGlobal("fetch", upstream);
  const hasBody = !["GET", "HEAD"].includes(method);
  const request = new NextRequest("http://learner.example/api/learner/v1/preferences", {
    method,
    headers: {
      Cookie: "pigfive_session=session-1",
      "Idempotency-Key": "request-1",
      ...(hasBody ? { "Content-Type": "application/json" } : {}),
    },
    body: hasBody ? JSON.stringify({ theme: "classic" }) : undefined,
  });

  const response = await handler(request, {
    params: Promise.resolve({ path: ["v1", "preferences"] }),
  });

  expect(response.status).toBe(200);
  const [, init] = upstream.mock.calls[0] as [URL, RequestInit];
  expect(init.method).toBe(method);
  expect(new Headers(init.headers).get("Cookie")).toBe("pigfive_session=session-1");
  expect(new Headers(init.headers).get("Idempotency-Key")).toBe("request-1");
  expect(init.body).toBe(hasBody ? JSON.stringify({ theme: "classic" }) : undefined);
});

const annotationPath = ["v1", "tasks", "task_1", "annotations", "analyze"];

it("forwards the email resend cooldown to the learner UI", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(
    { detail: "verification_resend_too_soon" },
    { status: 429, headers: { "Retry-After": "37" } },
  )));
  const request = new NextRequest("http://learner.example/api/learner/v1/auth/email-verifications", {
    method: "POST",
    body: JSON.stringify({ email: "learner@example.test" }),
  });
  const response = await POST(request, {
    params: Promise.resolve({ path: ["v1", "auth", "email-verifications"] }),
  });
  expect(response.status).toBe(429);
  expect(response.headers.get("retry-after")).toBe("37");
  expect(response.headers.get("cache-control")).toBe("no-store");
});

function annotationRequest(accept: string, delivery?: "modules") {
  return new NextRequest("http://learner.example/api/learner/" + annotationPath.join("/"), {
    method: "POST",
    headers: {
      Accept: accept,
      "Content-Type": "application/json",
      Cookie: "pigfive_session=session-1",
      "Idempotency-Key": "request-1",
    },
    body: JSON.stringify({
      expected_version: 4,
      analysis_mode: "intensive_reading",
      delivery,
    }),
  });
}

it("begins the AG-UI run before the existing annotation API resolves", async () => {
  vi.stubEnv("PIGFIVE_LEARNER_API_URL", "http://app:8000/learner");
  let resolveUpstream!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => {
    resolveUpstream = resolve;
  });
  const upstream = vi.fn(() => pending);
  vi.stubGlobal("fetch", upstream);
  const response = await POST(annotationRequest("text/event-stream, application/json"), {
    params: Promise.resolve({ path: annotationPath }),
  });
  expect(response.headers.get("content-type")).toContain("text/event-stream");
  expect(response.headers.get("cache-control")).toContain("no-store");

  const reader = response.body!.getReader();
  const decode = (bytes: Uint8Array) => JSON.parse(new TextDecoder().decode(bytes).slice(6));
  const started = decode((await reader.read()).value!);
  expect(started).toMatchObject({ type: "RUN_STARTED", threadId: "task_1" });

  const result = {
    analysis_id: "analysis_1",
    agent_plan: {
      protocol_version: "1.0.0",
      ui_components: [
        {
          component: "knowledge_cards",
          priority: 3,
          artifact_refs: ["knowledge_cards", "remote_html"],
        },
        { component: "self_check", priority: 1, artifact_refs: ["next_check"] },
        { component: "unknown_widget", priority: 2, artifact_refs: [] },
      ],
    },
  };
  resolveUpstream(Response.json(result));
  expect(decode((await reader.read()).value!)).toEqual({
    type: "STATE_SNAPSHOT",
    snapshot: { result },
  });
  expect(decode((await reader.read()).value!)).toMatchObject({
    type: "CUSTOM",
    name: "binnagent.a2ui.surface",
    value: {
      version: "1.0",
      createSurface: {
        components: [
          {
            id: "root",
            component: "Column",
            children: ["self_check", "knowledge_cards"],
          },
          { id: "self_check", artifacts: ["next_check"] },
          { id: "knowledge_cards", artifacts: ["knowledge_cards"] },
        ],
      },
    },
  });
  expect(decode((await reader.read()).value!)).toEqual({
    ...started,
    type: "RUN_FINISHED",
  });
  expect((await reader.read()).done).toBe(true);
  expect(upstream).toHaveBeenCalledOnce();
  expect(upstream).toHaveBeenCalledWith(
    new URL("http://app:8000/learner/" + annotationPath.join("/")),
    expect.objectContaining({
      body: JSON.stringify({
        expected_version: 4,
        analysis_mode: "intensive_reading",
      }),
      headers: expect.any(Headers),
    }),
  );
});

it("forwards each opted-in upstream module before the upstream stream closes", async () => {
  const encoder = new TextEncoder();
  let send!: ReadableStreamDefaultController<Uint8Array>;
  const upstream = vi.fn().mockResolvedValue(
    new Response(
      new ReadableStream({
        start(controller) {
          send = controller;
        },
      }),
      { headers: { "Content-Type": "text/event-stream; charset=utf-8" } },
    ),
  );
  vi.stubGlobal("fetch", upstream);
  const response = await POST(annotationRequest("text/event-stream", "modules"), {
    params: Promise.resolve({ path: annotationPath }),
  });
  const reader = response.body!.getReader();
  const chunk = 'data: {"type":"CUSTOM","name":"binnagent.intensive.module"}\n\n';
  send.enqueue(encoder.encode(chunk));
  expect(new TextDecoder().decode((await reader.read()).value)).toBe(chunk);
  expect(new Headers(upstream.mock.calls[0]![1].headers).get("Accept")).toContain(
    "text/event-stream",
  );
  expect(response.headers.get("X-Accel-Buffering")).toBe("no");
  send.close();
  expect((await reader.read()).done).toBe(true);
});

it("keeps JSON callers on the same endpoint and forwards AG-UI conflicts as public errors", async () => {
  vi.stubEnv("PIGFIVE_LEARNER_API_URL", "http://app:8000/learner");
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Response.json(
        {
          code: "SESSION_CONFLICT",
          reason: "expected_version_mismatch",
          current_version: 5,
          internal: "private",
        },
        { status: 409 },
      ),
    ),
  );

  const context = { params: Promise.resolve({ path: annotationPath }) };
  const legacy = await POST(annotationRequest("application/json"), context);
  expect(legacy.status).toBe(409);
  expect(await legacy.json()).toMatchObject({
    code: "SESSION_CONFLICT",
    current_version: 5,
  });

  const streamed = await POST(annotationRequest("text/event-stream"), context);
  const frames = await streamed.text();
  expect(frames).toContain('"type":"RUN_ERROR"');
  expect(frames).toContain('"httpStatus":409');
  expect(frames).toContain('"current_version":5');
  expect(frames).not.toContain("private");
  expect(frames).not.toContain("RUN_FINISHED");
});

it("cancels the in-flight upstream fetch when the browser closes the stream", async () => {
  vi.stubEnv("PIGFIVE_LEARNER_API_URL", "http://app:8000/learner");
  const upstream = vi.fn(
    (_url: URL, init: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        const signal = init.signal!;
        signal.addEventListener("abort", () => reject(signal.reason), {
          once: true,
        });
      }),
  );
  vi.stubGlobal("fetch", upstream);
  const response = await POST(annotationRequest("text/event-stream"), {
    params: Promise.resolve({ path: annotationPath }),
  });
  const reader = response.body!.getReader();
  await reader.read();
  expect(upstream).toHaveBeenCalledOnce();
  const [, init] = upstream.mock.calls[0]!;
  await reader.cancel();
  expect(init.signal?.aborted).toBe(true);
});
