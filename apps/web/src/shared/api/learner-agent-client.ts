import { EventSchema } from "@ag-ui/core/schemas";
import { createParser } from "eventsource-parser";

import { fetchLearner, LearnerApiError, publicErrorBody, readLearnerJson } from "./api-client";
import { readIntensiveModuleUpdate, type IntensiveModuleUpdate } from "./intensive-module-update";
import {
  AG_UI_CONTENT_TYPE,
  EventType,
  INTENSIVE_MODULE_EVENT,
  INTENSIVE_SURFACE_EVENT,
  UNAVAILABLE_AGENT_RUN,
} from "./learner-agent-protocol";

interface AgentResult<T> {
  result: T;
  surface?: unknown;
}

interface AgentRequestOptions {
  signal?: AbortSignal;
  idempotencyKey?: string;
  onIntensiveModule?: (update: IntensiveModuleUpdate) => void;
}

export async function requestLearnerAgent<T>(
  threadId: string,
  path: string,
  body: object,
  { signal, idempotencyKey, onIntensiveModule }: AgentRequestOptions = {},
): Promise<AgentResult<T>> {
  try {
    const response = await fetchLearner(path, {
      method: "POST",
      headers: {
        Accept: `${AG_UI_CONTENT_TYPE}, application/json`,
        ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
      },
      body: JSON.stringify(body),
      signal,
    });

    if (
      !response.ok ||
      response.headers.get("content-type")?.split(";")[0] !== AG_UI_CONTENT_TYPE
    ) {
      return { result: await readLearnerJson<T>(response) };
    }
    return await readAgentRun<T>(response, threadId, onIntensiveModule);
  } catch (error) {
    if (signal?.aborted || error instanceof LearnerApiError) throw error;
    throw new LearnerApiError(UNAVAILABLE_AGENT_RUN, 503);
  }
}

async function readAgentRun<T>(
  response: Response,
  threadId: string,
  onIntensiveModule: AgentRequestOptions["onIntensiveModule"],
): Promise<AgentResult<T>> {
  const reader = response.body?.getReader();
  if (!reader) throw new Error("Missing AG-UI stream");
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let runId: string | undefined;
  let result: T | undefined;
  let surface: unknown;
  let finished = false;

  const parser = createParser({
    onEvent({ data }) {
      const event = EventSchema.parse(JSON.parse(data));
      if (finished) throw new Error("AG-UI event after terminal event");
      if (event.type === EventType.RUN_STARTED) {
        if (runId || !event.runId || event.threadId !== threadId) {
          throw new Error("Invalid AG-UI run");
        }
        runId = event.runId;
        return;
      }
      if (!runId) throw new Error("Missing AG-UI run start");
      switch (event.type) {
        case EventType.STATE_SNAPSHOT: {
          const value: unknown = event.snapshot?.result;
          if (!value || typeof value !== "object" || Array.isArray(value)) {
            throw new Error("Invalid learner result");
          }
          result = value as T;
          break;
        }
        case EventType.CUSTOM: {
          if (event.name === INTENSIVE_SURFACE_EVENT) surface = event.value;
          if (event.name === INTENSIVE_MODULE_EVENT && onIntensiveModule) {
            const update = readIntensiveModuleUpdate(event.value);
            if (update) onIntensiveModule(update);
          }
          break;
        }
        case EventType.RUN_ERROR: {
          const status: unknown = event.metadata?.httpStatus;
          const metadata = publicErrorBody(event.metadata?.publicError);
          throw new LearnerApiError(
            { ...metadata, code: metadata.code ?? event.code },
            typeof status === "number" && status >= 400 && status <= 599 ? status : 503,
          );
        }
        case EventType.RUN_FINISHED:
          if (event.runId !== runId || event.threadId !== threadId || result === undefined) {
            throw new Error("Invalid AG-UI completion");
          }
          finished = true;
          break;
      }
    },
  });

  try {
    while (!finished) {
      const { value, done } = await reader.read();
      if (done) {
        parser.feed(decoder.decode());
        break;
      }
      parser.feed(decoder.decode(value, { stream: true }));
    }
    if (!finished || result === undefined) throw new Error("Incomplete learner run");
    return { result, surface };
  } finally {
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
