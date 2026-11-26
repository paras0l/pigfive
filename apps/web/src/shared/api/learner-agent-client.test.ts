import { afterEach, expect, it, vi } from "vitest";

import { requestLearnerAgent } from "./learner-agent-client";

const start = { type: "RUN_STARTED", threadId: "task_1", runId: "run_1" };
const finish = { ...start, type: "RUN_FINISHED" };
const state = {
  type: "STATE_SNAPSHOT",
  snapshot: { result: { answer: "原句证据" } },
};
const surface = {
  type: "CUSTOM",
  name: "binnagent.a2ui.surface",
  value: { version: "1.0" },
};
const path = "/v1/tasks/task_1/annotations/analyze";

function events(...frames: object[]) {
  const bytes = new TextEncoder().encode(
    frames.map((event) => `data: ${JSON.stringify(event)}\r\n\r\n`).join(""),
  );
  let cursor = 0;
  return new Response(
    new ReadableStream({
      pull(controller) {
        if (cursor >= bytes.length) controller.close();
        else controller.enqueue(bytes.subarray(cursor, ++cursor));
      },
    }),
    { headers: { "Content-Type": "text/event-stream; charset=utf-8" } },
  );
}

afterEach(() => vi.unstubAllGlobals());

it("assembles fragmented UTF-8 and commits a result and surface together after completion", async () => {
  const fetch = vi.fn().mockResolvedValue(events(start, state, surface, finish));
  vi.stubGlobal("fetch", fetch);
  await expect(requestLearnerAgent("task_1", path, {})).resolves.toEqual({
    result: { answer: "原句证据" },
    surface: { version: "1.0" },
  });
  expect(fetch).toHaveBeenCalledOnce();
});

it.each([
  ["truncated", []],
  ["wrong run", [{ ...finish, runId: "another_run" }]],
  ["wrong thread", [{ ...finish, threadId: "another_task" }]],
])("rejects a %s result without repeating the POST", async (_name, tail) => {
  const fetch = vi.fn().mockResolvedValue(events(start, state, ...tail));
  vi.stubGlobal("fetch", fetch);
  await expect(requestLearnerAgent("task_1", path, {})).rejects.toMatchObject({
    code: "TEMPORARY_UNAVAILABLE",
  });
  expect(fetch).toHaveBeenCalledOnce();
});

it("preserves public conflicts from the existing task commands", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      events(start, {
        type: "RUN_ERROR",
        message: "Some upstream error",
        metadata: {
          httpStatus: 409,
          publicError: { code: "SESSION_CONFLICT", current_version: 7 },
        },
      }),
    ),
  );
  await expect(requestLearnerAgent("task_1", path, {})).rejects.toMatchObject({
    code: "SESSION_CONFLICT",
    currentVersion: 7,
    status: 409,
  });
});

it("uses the negotiated JSON response and preserves command idempotency", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({ answer: "原句证据" }));
  vi.stubGlobal("fetch", fetch);
  await expect(
    requestLearnerAgent(
      "task_1",
      path,
      { expected_version: 3 },
      {
        idempotencyKey: "original-command-key",
      },
    ),
  ).resolves.toEqual({ result: { answer: "原句证据" } });
  const [, init] = fetch.mock.calls[0] as [string, RequestInit];
  expect(new Headers(init.headers).get("Idempotency-Key")).toBe("original-command-key");
  expect(init.body).toBe(JSON.stringify({ expected_version: 3 }));
  expect(fetch).toHaveBeenCalledOnce();
});
